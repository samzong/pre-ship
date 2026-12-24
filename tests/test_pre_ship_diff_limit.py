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

    def test_staged_limit_lockfiles_local_attrs_and_renames(self):
        self.stage('app.py', lines(250))
        self.commit('at limit')
        self.run_git('mv', 'app.py', 'moved.py')
        self.commit('rename zero')
        for name in ('pnpm-lock.yaml', 'uv.lock', 'Cargo.lock', 'go.sum', 'go.work.sum'):
            self.stage(name, lines(300, name))
        self.commit('lockfiles ok')
        self.stage('over.py', lines(251))
        self.assertEqual(0, subprocess.run([str(SCRIPT), 'record', 'staged', '--verdict', 'EXEMPTED', '--reply', 'EXEMPT', '--reason', 'x'], cwd=self.repo, env=self.env, capture_output=True).returncode)
        self.assertIn('hard limit of 250', self.run_git('commit', '-sm', 'agent over', code=1).stderr)
        self.manual()
        self.assertIn('251 lines', self.run_git('commit', '-sm', 'human over', code=1).stderr)
        self.stage('.gitattributes', 'over.py pre-ship-large-diff\n')
        self.assertIn('hard limit of 250', self.run_git('commit', '-sm', 'repo attr ignored', code=1).stderr)
        local = self.repo / '.git/info/attributes'
        local.parent.mkdir(exist_ok=True)
        local.write_text('over.py pre-ship-large-diff\n')
        self.run_git('commit', '-qsm', 'local attr ok')

    def test_push_multi_commit_main_merge_and_stack_parent_child(self):
        remote = self.root / 'origin.git'
        self.run_git('init', '--bare', '-q', str(remote))
        self.run_git('remote', 'add', 'origin', str(remote))
        self.run_git('checkout', '-q', '-b', 'main')
        self.stage('m1.py', lines(150, 'm1'))
        self.commit('m1')
        self.stage('m2.py', lines(150, 'm2'))
        self.commit('m2')
        self.run_git('-C', str(remote), 'fetch', '-q', str(self.repo), 'HEAD:refs/heads/main')
        self.run_git('fetch', '-q', 'origin')
        self.manual()
        self.stage('m3.py', 'tiny\n')
        self.run_git('commit', '-qsm', 'human 1 line on 300-line main')
        self.run_git('push', 'origin', 'HEAD:refs/heads/main')
        self.env['AI_AGENT'] = 'fixture'
        self.run_git('checkout', '-q', '-b', 'feat/merge-test', 'HEAD~2')
        self.stage('f.py', 'feat\n')
        self.commit('feat')
        self.run_git('merge', '--no-commit', '--no-ff', 'main')
        self.commit('merge 300-line main into feat')
        self.run_git('checkout', '-q', '-b', 'feat/l1', 'main')
        self.stage('l1a.py', lines(140, 'a'))
        self.commit('l1a')
        self.stage('l1b.py', lines(140, 'b'))
        self.commit('l1b')
        self.record('committed')
        self.assertIn('280 lines', self.run_git('push', 'origin', 'HEAD:refs/heads/feat/l1', code=1).stderr)
        self.manual()
        self.assertIn('280 lines', self.run_git('push', 'origin', 'HEAD:refs/heads/feat/l1', code=1).stderr)
        self.env['AI_AGENT'] = 'fixture'
        self.run_git('reset', '--hard', '-q', 'HEAD~1')
        self.stage('l1b.py', lines(60, 'b'))
        self.commit('l1 within 200')
        self.record('committed')
        self.run_git('push', 'origin', 'HEAD:refs/heads/feat/l1')
        self.run_git('checkout', '-q', '-b', 'feat/l2')
        self.stage('l2.py', lines(200, 'l2'))
        self.commit('l2')
        self.record('committed')
        self.run_git('push', 'origin', 'HEAD:refs/heads/feat/l2')
        self.run_git('checkout', '-q', 'feat/l1')
        self.stage('l1c.py', lines(100, 'c'))
        self.commit('l1 crosses 300 with child pushed')
        self.record('committed')
        self.assertIn('300 lines', self.run_git('push', 'origin', 'HEAD:refs/heads/feat/l1', code=1).stderr)


if __name__ == '__main__':
    unittest.main()
