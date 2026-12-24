import subprocess
import unittest

from test_pre_ship_gate import SCRIPT
from test_pre_ship_git import GitHookFixture


def lines(count, prefix='line'):
    return ''.join(f'{prefix}_{index}\n' for index in range(count))


class DiffAdditionsGateTests(GitHookFixture):
    def manual_environment(self):
        for key in ['CLAUDECODE', 'AI_AGENT', 'CLAUDE_CODE_SESSION_ID', 'CODEX_SESSION_ID', 'CODEX_THREAD_ID', 'ANTIGRAVITY_AGENT']:
            self.env.pop(key, None)

    def test_staged_limit_blocks_agents_humans_and_exemptions_at_251_lines(self):
        self.stage('app.py', lines(250))
        self.commit('at limit')
        self.stage('over.py', lines(251))
        result = subprocess.run([str(SCRIPT), 'record', 'staged', '--verdict', 'EXEMPTED', '--reply', 'EXEMPT', '--reason', 'trying bypass'], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)
        error = self.run_git('commit', '-sm', 'over limit agent', code=1).stderr
        self.assertIn('251 lines', error)
        self.assertIn('hard limit of 250', error)
        self.assertIn('Exemptions are not accepted', error)
        self.manual_environment()
        error = self.run_git('commit', '-sm', 'over limit human', code=1).stderr
        self.assertIn('251 lines', error)

    def test_lockfiles_and_local_attributes_bypass_but_repo_gitattributes_does_not(self):
        for name in ('pnpm-lock.yaml', 'uv.lock', 'Cargo.lock', 'go.sum', 'go.work.sum'):
            with self.subTest(lockfile=name):
                self.stage(name, lines(320, name))
        self.commit('lockfiles allowed')
        self.stage('gen.go', lines(260, 'gen'))
        self.stage('.gitattributes', 'gen.go pre-ship-large-diff\n')
        self.record()
        self.assertIn('hard limit of 250', self.run_git('commit', '-sm', 'repo attr ignored', code=1).stderr)
        local = self.repo / '.git' / 'info' / 'attributes'
        local.parent.mkdir(exist_ok=True)
        local.write_text('gen.go pre-ship-large-diff\n')
        self.commit('local attr allowed')

    def test_multi_commit_push_blocks_agent_and_human_and_respects_stack_base(self):
        remote = self.root / 'origin.git'
        self.run_git('init', '--bare', '-q', str(remote))
        self.run_git('remote', 'add', 'origin', str(remote))
        self.run_git('checkout', '-q', '-b', 'main')
        self.stage('base.py', 'base\n')
        self.commit('base')
        self.run_git('-C', str(remote), 'fetch', '-q', str(self.repo), 'HEAD:refs/heads/main')
        self.run_git('fetch', '-q', 'origin')

        self.run_git('checkout', '-q', '-b', 'feat/layer1')
        self.stage('l1_a.py', lines(140, 'a'))
        self.commit('layer1 part 1')
        self.stage('l1_b.py', lines(140, 'b'))
        self.commit('layer1 part 2')
        self.record('committed')
        error = self.run_git('push', 'origin', 'HEAD:refs/heads/feat/layer1', code=1).stderr
        self.assertIn('280 lines', error)
        self.manual_environment()
        error = self.run_git('push', 'origin', 'HEAD:refs/heads/feat/layer1', code=1).stderr
        self.assertIn('280 lines', error)

        self.env['AI_AGENT'] = 'fixture'
        self.run_git('reset', '--hard', '-q', 'HEAD~1')
        self.stage('l1_b.py', lines(60, 'b'))
        self.commit('layer1 within 200')
        self.record('committed')
        self.run_git('push', 'origin', 'HEAD:refs/heads/feat/layer1')

        self.run_git('checkout', '-q', '-b', 'feat/layer2')
        self.stage('l2.py', lines(200, 'l2'))
        self.commit('layer2 200 lines')
        self.record('committed')
        self.run_git('push', 'origin', 'HEAD:refs/heads/feat/layer2')

        self.stage('l2_extra.py', lines(60, 'x'))
        self.commit('layer2 crosses 250')
        self.record('committed')
        error = self.run_git('push', 'origin', 'HEAD:refs/heads/feat/layer2', code=1).stderr
        self.assertIn('260 lines', error)

    def test_rename_counts_zero_additions(self):
        self.stage('orig.py', lines(240, 'orig'))
        self.commit('orig')
        self.run_git('mv', 'orig.py', 'moved.py')
        self.commit('rename only')


if __name__ == '__main__':
    unittest.main()
