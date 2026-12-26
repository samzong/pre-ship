import json
import subprocess
import unittest

from test_pre_ship_gate import SCRIPT
from test_pre_ship_git import GitHookFixture


def lines(count, prefix='line'):
    return ''.join(f'{prefix}_{i}\n' for i in range(count))


class DiffAdditionsGateTests(GitHookFixture):
    def manual(self):
        for k in ['CLAUDECODE', 'AI_AGENT', 'CLAUDE_CODE_SESSION_ID', 'CODEX_SESSION_ID', 'CODEX_THREAD_ID', 'ANTIGRAVITY_AGENT']:
            self.env.pop(k, None)

    def test_staged_tiers_lockfiles_local_attrs_and_bound_large_diff_auth(self):
        self.stage('app.py', lines(250))
        self.assertEqual('', self.commit('at 250').stderr)
        self.run_git('mv', 'app.py', 'moved.py')
        self.commit('rename zero')
        for name in ('pnpm-lock.yaml', 'uv.lock', 'Cargo.lock', 'go.sum', 'go.work.sum'):
            self.stage(name, lines(450, name))
        self.commit('lockfiles ok')
        self.stage('mid.py', lines(200, 'm'))
        self.stage('test_mid.py', lines(100, 'tm'))
        res = self.commit('review band 300')
        self.assertIn('300 lines (100 in tests, 33%)', res.stderr)
        self.assertIn('Revisit the design', res.stderr)
        self.stage('over.py', lines(301, 'o'))
        self.stage('test_over.py', lines(100, 'to'))
        self.assertEqual(0, subprocess.run([str(SCRIPT), 'record', 'staged', '--verdict', 'EXEMPTED', '--reply', 'EXEMPT', '--reason', 'x'], cwd=self.repo, env=self.env, capture_output=True).returncode)
        err = self.run_git('commit', '-sm', 'agent over', code=1).stderr
        self.assertIn('default limit of 400', err)
        self.assertIn('100 in tests, 25%', err)
        self.assertIn('near-400-line pull requests', err)
        self.assertIn('even when a split is possible', err)
        self.manual()
        self.assertIn('401 lines', self.run_git('commit', '-sm', 'human over', code=1).stderr)
        self.stage('.gitattributes', 'over.py pre-ship-large-diff\n')
        self.assertIn('default limit of 400', self.run_git('commit', '-sm', 'repo attr ignored', code=1).stderr)
        self.run_git('rm', '-q', '--cached', '-f', '.gitattributes')
        (self.repo / '.gitattributes').unlink()
        self.assertNotEqual(0, subprocess.run([str(SCRIPT), 'record-large-diff', 'staged', '--scope', '   '], cwd=self.repo, env=self.env, capture_output=True).returncode)
        rec = subprocess.run([str(SCRIPT), 'record-large-diff', 'staged', '--scope', 'indivisible abort fix', '--json'], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(0, rec.returncode, rec.stderr)
        data = json.loads(rec.stdout)
        self.assertEqual(('large-diff-staged', 401, 100), (data['mode'], data['additions'], data['test_additions']))
        self.stage('extra.py', 'bump\n')
        self.assertIn('402 lines', self.run_git('commit', '-sm', 'mutated index invalidates receipt', code=1).stderr)
        self.run_git('rm', '-q', '--cached', '-f', 'extra.py')
        (self.repo / 'extra.py').unlink()
        self.run_git('commit', '-qsm', 'authorized large staged commit')
        self.stage('gen.py', lines(405, 'g'))
        sub = self.repo / 'sub'
        sub.mkdir()
        local = self.repo / '.git/info/attributes'
        local.parent.mkdir(exist_ok=True)
        local.write_text('sub/gen.py pre-ship-large-diff\n')
        next((self.root / '.cache/pre-ship').glob('*-large-diff.json')).write_text('[]')
        self.assertIn('default limit of 400', self.run_git('commit', '-sm', 'corrupt receipt fails closed', code=1).stderr)
        self.assertEqual(0, subprocess.run([str(SCRIPT), 'record-large-diff', 'staged', '--scope', 'subdir cwd matches root'], cwd=sub, env=self.env, capture_output=True).returncode)
        local.write_text('gen.py pre-ship-large-diff\n')
        self.run_git('commit', '-qsm', 'local attr ok')

    def test_push_tiers_main_merge_stack_and_bound_large_diff_auth(self):
        remote = self.root / 'origin.git'
        self.run_git('init', '--bare', '-q', str(remote))
        self.run_git('remote', 'add', 'origin', str(remote))
        self.run_git('checkout', '-q', '-b', 'main')
        self.stage('m1.py', lines(250, 'm1'))
        self.commit('m1')
        self.stage('m2.py', lines(250, 'm2'))
        self.commit('m2')
        self.run_git('-C', str(remote), 'fetch', '-q', str(self.repo), 'HEAD:refs/heads/main')
        self.run_git('fetch', '-q', 'origin')
        self.manual()
        self.stage('m3.py', 'tiny\n')
        self.run_git('commit', '-qsm', 'human 1 line on 500-line main')
        self.run_git('push', 'origin', 'HEAD:refs/heads/main')
        self.env['AI_AGENT'] = 'fixture'
        self.run_git('checkout', '-q', '-b', 'feat/merge-test', 'HEAD~2')
        self.stage('f.py', 'feat\n')
        self.commit('feat')
        self.run_git('merge', '--no-commit', '--no-ff', 'main')
        self.commit('merge 500-line main into feat')
        self.run_git('checkout', '-q', '-b', 'feat/l1', 'main')
        self.stage('l1a.py', lines(220, 'a'))
        self.commit('l1a')
        self.stage('l1b.py', lines(220, 'b'))
        self.commit('l1b')
        self.record('committed')
        self.assertIn('440 lines', self.run_git('push', 'origin', 'HEAD:refs/heads/feat/l1', code=1).stderr)
        self.manual()
        self.assertIn('440 lines', self.run_git('push', 'origin', 'HEAD:refs/heads/feat/l1', code=1).stderr)
        self.env['AI_AGENT'] = 'fixture'
        rec = subprocess.run([str(SCRIPT), 'record-large-diff', 'push', '--scope', 'indivisible layer', '--json'], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(0, rec.returncode, rec.stderr)
        self.assertEqual('large-diff-push', json.loads(rec.stdout)['mode'])
        self.assertIn('440 lines', self.run_git('push', 'origin', 'HEAD:refs/heads/feat/other', code=1).stderr)
        self.run_git('push', 'origin', 'HEAD:refs/heads/feat/l1')
        self.run_git('checkout', '-q', '-b', 'feat/l2')
        self.stage('l2.py', lines(300, 'l2'))
        self.commit('l2')
        self.record('committed')
        self.assertIn('300 lines', self.run_git('push', 'origin', 'HEAD:refs/heads/feat/l2').stderr)
        self.run_git('checkout', '-q', 'feat/l1')
        self.stage('l1c.py', lines(10, 'c'))
        self.commit('l1 mutated invalidates push receipt')
        self.record('committed')
        self.assertIn('450 lines', self.run_git('push', 'origin', 'HEAD:refs/heads/feat/l1', code=1).stderr)


if __name__ == '__main__':
    unittest.main()
