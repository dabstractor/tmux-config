#!/usr/bin/env python3
"""Run: python3 -B tests/close-lifecycle.py. All input goes to private PTYs."""
import json
import runpy
import os
import subprocess
import time
import unittest

from harness import ROOT, Server

P = b'\0'  # terminal Ctrl+Space


class Close(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.addCleanup(self.server.stop)
        self.tm = self.server.tmux
        self.fd = self.server.start()

    def keys(self, data, delay=.15):
        os.write(self.fd, data)
        return self.server.read(self.fd, delay)

    def active(self):
        return self.tm('list-clients', '-F', '#{session_id} #{window_id} #{pane_id}').split()

    def table(self):
        return self.tm('list-clients', '-F', '#{client_key_table}')

    def commit_ready(self):
        return self.tm('list-clients', '-F', '#{m:*:#{client_pid}:*,#{@close_commit_clients}}').splitlines()[0] == '1'

    def soft_close(self):
        # A previous close may already be armed. Wait for the new token.
        old = self.tm('show', '-gqv', '@close_heads')
        self.keys(P + b'c', 0)
        self.wait(lambda: self.tm('show', '-gqv', '@close_heads') != old and self.commit_ready(), timeout=1)
        self.assertEqual(self.table(), 'root')

    def stack(self):
        return json.loads(self.tm('show', '-gqv', '@close_stack') or '[]')

    def panes(self):
        return dict(line.split() for line in self.tm('list-panes', '-a', '-F', '#{pane_id} #{pane_pid}').splitlines())

    def windows(self):
        return self.tm('list-windows', '-t', 'main:', '-F', '#{window_id}').split()

    def wait(self, condition, timeout=2):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            if condition():
                return
            self.server.read(self.fd, .025)
        self.fail('condition timed out: ' + self.tm('show-messages')[:1200])

    def test_migration(self):
        keys = self.tm('list-keys')
        for key in ['C-q', 'M-c', 'C-S-c', 'c', 'C', 'C-w', 'C-c', 'u', 'q', 'Q',
                    'BSpace', 'C-BSpace', 'S-BSpace', 'v', 'C-v', 'V']:
            self.tm('bind', key, 'display-message', 'stale')
        for key in ('Q', 'M-u'):
            self.tm('bind', '-n', key, 'display-message', '@close_quick_tty')
            self.tm('bind', '-T', 'close-quick', key, 'display-message', 'stale')
        for _ in range(2):
            self.tm('source-file', self.server.config)
            self.assertEqual(keys, self.tm('list-keys'))
        for key, cmd in {'c':' pane ', 'C':' session ', 'C-c':' window ', 'C-w':' window ',
                         'u':' undo ', 'q':' quit ', 'Space':'display-panes',
                         '%':'split-window -h', 's':'split-window -v', 'C-t':'break-pane',
                         'T':'pane-to-session', 'w':'choose-tree -Zw', 'W':'choose-tree -s',
                         'M-w':'choose-tree -Z', 'C-v':'last-window', 'v':'last-pane',
                         'V':'session_history.sh toggle', 'C-S-BSpace':'session_history.sh pick',
                         'C-Space':'tmux-spyglass/scripts/open.sh', 'C-Enter':'auto_pane', 'C-n':'join-pane',
                         'x':'confirm-before', '&':'confirm-before'}.items():
            self.assertIn(cmd, self.tm('list-keys', '-T', 'prefix', key))
        self.assertNotRegex(keys, r'-T close-quick\s')
        for key in ['C-q', 'M-c', 'C-S-c', 'Q', 'BSpace', 'C-BSpace', 'S-BSpace']:
            self.assertNotRegex(keys, rf'prefix\s+{key}\s')
        self.assertNotRegex(keys, r'root\s+(M-u|Q)\s')

    def test_live_undo_and_quiet_timer(self):
        self.tm('split-window', '-h', '-b', 'cat')
        before = self.active(), self.panes()
        self.soft_close()
        self.assertNotEqual(self.active(), before[0])
        self.assertEqual(self.panes(), before[1])
        self.wait(lambda: 'pending' in self.tm('show', '-gqv', '@close_pending'))
        self.keys(P + b'u')
        self.assertEqual((self.active(), self.panes()), before)
        self.assertFalse(self.stack())
        self.assertFalse(self.tm('show', '-gqv', '@close_pending'))
        self.assertNotIn(b'returned 1', self.server.read(self.fd, 3.1))
        self.assertNotIn('returned 1', self.tm('show-messages'))
        self.assertEqual(self.table(), 'root')

    def test_v_stack_navigates_without_closing(self):
        _, first, original = self.active()
        self.tm('split-window', 'cat')
        newer = self.active()[2]
        self.keys(P + b'v')
        self.assertEqual(self.active()[2], original)
        self.keys(P + b'v')
        self.assertEqual(self.active()[2], newer)
        self.tm('new-window', 'cat')
        second = self.active()[1]
        self.keys(P + b'\x16')
        self.assertEqual(self.active()[1], first)
        self.keys(P + b'\x16')
        self.assertEqual(self.active()[1], second)
        self.assertEqual(len(self.panes()), 3)
        self.assertFalse(self.stack())

    def test_lowercase_prefixed_commit_and_bare_passthrough(self):
        self.tm('split-window', '-h', 'cat')
        victim = self.active()[2]
        self.soft_close()
        self.keys(b'zQq')
        self.assertEqual(self.tm('capture-pane', '-p').strip(), 'zQq')
        self.assertIn(victim, self.panes())
        self.keys(P + b'Q')
        self.assertIn(victim, self.panes())
        self.keys(P + b'q')
        self.wait(lambda: victim not in self.panes())
        self.assertFalse(self.stack())
        self.assertEqual(self.table(), 'root')
        self.assertEqual(len(self.panes()), 1)
        self.tm('split-window', '-h', 'cat')
        victim = self.active()[2]
        self.keys(P + b'c' + P + b'q')
        self.wait(lambda: victim not in self.panes())
        self.assertEqual(len(self.panes()), 1)

    def test_stale_commit_does_not_retarget_or_arm_quit(self):
        self.tm('split-window', '-h', 'cat')
        self.soft_close()
        old = self.tm('show', '-gqv', '@close_heads')
        self.keys(P + b'u')
        self.soft_close()
        before = self.panes(), self.stack()
        client = self.tm('list-clients', '-F', '#{client_name}')
        helper = self.server.home / '.config/tmux/scripts/soft-close.py'
        subprocess.run([helper, 'quit', self.server.sock, client, '_' + old, '1'],
                       check=True, env=self.server.env)
        self.assertEqual((self.panes(), self.stack()), before)
        self.assertEqual(self.table(), 'root')

    def test_ordinary_input_while_pending(self):
        self.tm('split-window', '-h', 'cat')
        victim = self.active()[2]
        for data, expected in [(b'abcQ', 'abcQ'), ('δ🙂'.encode(), 'δ🙂'),
                               (b'\x1b[200~Qpaste\x1b[201~', 'Qpaste')]:
            self.soft_close()
            dest = self.active()[2]
            before = self.tm('capture-pane', '-p', '-t', dest).strip()
            self.keys(data)
            self.assertEqual(self.tm('capture-pane', '-p', '-t', dest).strip(), before + expected)
            self.assertEqual(self.table(), 'root')
            self.assertEqual(self.stack()[-1]['id'], victim)
            self.keys(P + b'u')
            self.assertEqual(self.active()[2], victim)

    def test_native_key_routes_while_pending(self):
        second = self.tm('new-window', '-dP', '-F', '#{window_id}', 'cat')
        self.tm('split-window', '-h', 'cat')
        victim = self.active()[2]
        self.keys(P + b'c')
        self.keys(b'\x1bn')  # root Alt+n (keyboard Ctrl+Tab)
        self.assertEqual(self.active()[1], second)
        self.keys(P + b'u')
        self.assertEqual(self.active()[2], victim)
        self.keys(P + b'c' + P + b'%', .35)  # consecutive leader chords
        self.assertEqual(len(self.panes()), 4)
        self.assertEqual(self.table(), 'root')
        self.keys(P + b'u')
        self.assertEqual(self.active()[2], victim)

    def test_copy_mode_and_prefixed_only(self):
        dest = self.active()[2]
        self.tm('copy-mode', '-t', dest)
        self.tm('split-window', '-h', 'cat')
        victim = self.active()[2]
        self.keys(P + b'c')
        self.assertEqual(self.table(), 'root')
        self.assertEqual(self.tm('list-clients', '-F', '#{pane_in_mode}'), '1')
        self.keys(b'q')
        self.assertEqual(self.tm('list-clients', '-F', '#{pane_in_mode}'), '0')
        self.keys(P + b'u')
        self.tm('set', '-g', '@close_quick_window', '0')
        self.keys(P + b'cQ', .3)
        self.assertEqual(self.table(), 'root')
        self.assertEqual(self.tm('capture-pane', '-p', '-t', dest).strip(), 'Q')
        self.keys(P + b'u')
        self.assertEqual(self.active()[2], victim)

    def test_undo_hint_is_not_a_prefix(self):
        self.tm('set', '-g', '@tubular_mode_bg', '#{?client_prefix,active,normal}')
        for _ in range(2):
            self.tm('source-file', self.server.config)
        self.tm('split-window', 'cat')
        self.soft_close()
        self.assertEqual(self.tm('list-clients', '-F', '#{E:@tubular_mode_bg}'), 'normal')
        self.keys(P)
        self.assertEqual(self.tm('list-clients', '-F', '#{E:@tubular_mode_bg}'), 'active')
        self.keys(b'u')
        self.assertFalse(self.stack())

    def test_quick_timeout_and_leader(self):
        self.tm('set', '-g', '@close_quick_window', '.45')
        self.tm('split-window', 'cat')
        before = self.active()
        self.soft_close()
        self.wait(lambda: not self.commit_ready())
        self.keys(P + b'q')
        self.assertEqual(self.table(), 'close-quit')
        self.assertEqual(self.stack()[-1]['id'], before[2])
        self.keys(b'\x1b')
        self.wait(lambda: self.table() == 'root')
        self.keys(b'Q')
        self.assertEqual(self.tm('capture-pane', '-p', '-t', self.active()[2]).strip(), 'Q')
        self.keys(P + b'u')
        self.assertEqual(before, self.active())
        self.keys(P + b'c')
        self.keys(P, .6)
        self.assertEqual(self.table(), 'prefix')  # stale timeout didn't reset leader
        self.keys(b'u')
        self.assertEqual(before, self.active())

    def test_stack_window_order_and_promotion(self):
        self.tm('new-window', 'cat')
        self.tm('new-window', '-d', 'cat')
        self.tm('split-window', 'cat')
        before = self.active(), self.windows(), self.panes()
        self.keys(P + b'c')
        self.keys(P + b'c')  # last pane promotes to window
        self.assertEqual([e['kind'] for e in self.stack()], ['pane', 'window'])
        self.assertEqual(len(self.windows()), 2)
        self.keys(P + b'u')
        self.assertEqual(self.windows(), before[1])
        self.keys(P + b'u')
        self.assertEqual((self.active(), self.windows(), self.panes()), before)
        for key in (b'\x03', b'\x17'):
            self.keys(P + key)
            self.assertEqual(len(self.windows()), 2)
            self.keys(P + b'u')
            self.assertEqual((self.active(), self.windows(), self.panes()), before)

    def test_one_holder_independent_expiry_and_commit(self):
        self.tm('set', '-g', '@close_grace_pane', '.9')
        self.tm('new-window', 'cat')
        self.tm('split-window', 'cat')
        first = self.active()[2]
        self.soft_close()
        second = self.active()[2]
        self.soft_close()
        a, b = self.stack()
        self.assertEqual(a['hold'], b['hold'])
        self.assertEqual(len(self.tm('list-sessions').splitlines()), 2)
        self.assertNotEqual(a['parked'], b['parked'])
        self.wait(lambda: first not in self.panes())
        self.assertIn(second, self.panes())
        self.wait(lambda: len(self.stack()) == 1)
        self.keys(P + b'q')
        self.wait(lambda: self.tm('list-sessions', '-F', '#S') == 'main')
        self.assertNotIn(second, self.panes())

    def test_concurrent_clients_share_only_the_holder(self):
        self.tm('new-session', '-ds', 'other', 'cat')
        other = self.server.attach('other')
        for session in ('main:', 'other:'):
            self.tm('split-window', '-t', session, 'cat')
        os.write(self.fd, P + b'c')
        os.write(other, P + b'c')
        self.wait(lambda: len(self.stack()) == 2)
        a, b = self.stack()
        self.assertEqual(a['hold'], b['hold'])
        self.assertNotEqual(a['owner'], b['owner'])
        self.keys(P + b'u')
        self.wait(lambda: len(self.stack()) == 1)
        os.write(other, P + b'q')
        self.wait(lambda: not self.stack())
        sessions = self.tm('list-sessions', '-F', '#S #{window_panes}').splitlines()
        self.assertEqual(sorted(sessions), ['main 2', 'other 1'])

    def test_holder_visit_returns_every_window(self):
        self.tm('new-window', 'cat')
        self.tm('split-window', 'cat')
        before = self.panes()
        self.soft_close()
        self.soft_close()
        self.tm('switch-client', '-t', self.stack()[0]['hold'] + ':')
        self.wait(lambda: self.tm('list-sessions', '-F', '#S') == 'main')
        self.assertFalse(self.stack())
        self.assertEqual(self.active()[0], '$0')
        self.assertEqual(self.panes(), before)

    def test_shared_holder_changed_work_and_guard(self):
        helper = runpy.run_path(str(ROOT / 'scripts/soft-close.py'))
        self.tm('new-window', 'cat')
        self.tm('new-window', 'cat')
        self.soft_close()
        self.soft_close()
        a, b = self.stack()
        self.tm('split-window', '-t', b['parked'], 'cat')
        before = self.panes()
        helper['destroy'](helper['Tmux'](self.server.sock), b)
        self.assertEqual(self.panes(), before)
        self.keys(P + b'q')
        self.wait(lambda: b['parked'] in self.windows())
        self.assertEqual(self.panes(), before)
        self.assertEqual(self.stack(), [a])
        self.keys(P + b'u')
        self.wait(lambda: self.tm('list-sessions', '-F', '#S') == 'main')
        self.assertEqual(self.panes(), before)

    def test_reconcile_lost_state_and_name_collision(self):
        self.tm('split-window', 'cat')
        before = self.panes()
        self.soft_close()
        self.tm('set', '-gu', '@close_clock', ';', 'set', '-gu', '@close_stack')
        self.tm('source-file', self.server.config)
        self.assertEqual(self.tm('list-sessions', '-F', '#S'), 'main')
        self.assertEqual(self.panes(), before)
        self.assertFalse(self.tm('show', '-gqv', '@close_pending'))
        self.tm('new-session', '-ds', '__tmux_close_hold__', 'cat')
        before = self.panes()
        self.keys(P + b'c')
        self.assertFalse(self.stack())
        self.assertEqual(self.panes(), before)
        self.assertEqual(len(self.windows()), 2)

    def test_last_window_and_session(self):
        before = self.active(), self.panes()
        self.keys(P + b'c')
        self.assertEqual(self.stack()[0]['kind'], 'session')
        self.assertNotEqual(self.active()[0], before[0][0])
        self.assertEqual(self.tm('list-sessions', '-F', '#{session_id}').count('$'), 2)
        self.keys(P + b'u')
        self.assertEqual(self.active(), before[0])
        self.assertEqual(self.panes()[before[0][2]], before[1][before[0][2]])
        self.keys(P + b'C')
        self.keys(P + b'q')
        self.assertNotIn(before[0][2], self.panes())

    def test_expiry_and_reclose(self):
        self.tm('split-window', 'cat')
        self.tm('set', '-g', '@close_grace_pane', '.65')
        victim = self.active()[2]
        self.keys(P + b'c')
        self.keys(P + b'u')
        self.tm('set', '-g', '@close_grace_pane', '1.25')
        self.keys(P + b'c', .8)
        self.assertIn(victim, self.panes())
        self.wait(lambda: victim not in self.panes())
        self.wait(lambda: not self.tm('show', '-gqv', '@close_pending'))
        self.assertEqual(len(self.panes()), 1)
        self.assertEqual(self.table(), 'root')

    def test_final_guard_rechecks_session_contents(self):
        # Simulate work arriving *after* the Python validation, as tmux is
        # about to process the destroy command. The server must veto it.
        helper = runpy.run_path(str(ROOT / 'scripts/soft-close.py'))
        self.tm('new-window', 'cat')
        self.keys(P + b'C')
        entry = self.stack()[0]
        tx = helper['Tmux'](self.server.sock)
        self.assertTrue(helper['protected'](tx, entry, tx.sessions()))
        self.tm('split-window', '-t', entry['hold'] + ':', 'cat')
        before = self.panes()
        helper['destroy'](tx, entry)
        self.assertEqual(self.panes(), before)

    def test_inactive_session_expires_but_not_the_landing_workspace(self):
        self.tm('new-window', 'cat')
        self.tm('split-window', 'cat')
        self.tm('set', '-g', '@close_grace_session', '.6')
        self.keys(P + b'C')
        landing = self.active()[2]
        self.wait(lambda: not self.stack())
        self.assertEqual(list(self.panes()), [landing])

    def test_session_adoption_and_changed_work(self):
        self.tm('set', '-g', '@close_grace_session', '.65')
        self.keys(P + b'C')
        landing = self.active()[0]
        self.tm('switch-client', '-t', 'main:')
        self.tm('switch-client', '-t', landing + ':')
        self.wait(lambda: not self.stack())
        self.assertIn('main', self.tm('list-sessions', '-F', '#S'))
        self.tm('new-window', 'cat')
        self.keys(P + b'\x17')
        held = self.stack()[0]['hold']
        self.tm('split-window', '-t', held + ':', 'cat')
        before = self.panes()
        self.keys(P + b'q')
        self.assertEqual(self.panes(), before)
        self.assertFalse(self.stack())

    def test_missing_parent_and_picker(self):
        self.tm('new-window', 'cat')
        self.tm('split-window', 'cat')
        victim = self.active()[2]
        self.tm('set', '-g', '@close_quick_window', '0')
        self.keys(P + b'c')
        def pick(*args):
            return subprocess.run([ROOT/'scripts/switch-or-new.sh', *args], env=self.server.env,
                                  capture_output=True, text=True, check=True)
        rows = pick('panes', self.server.sock)
        self.assertFalse(rows.stderr)
        self.assertNotIn(victim, rows.stdout)
        self.assertIn(self.active()[2], rows.stdout)
        tmp = self.server.home
        (tmp/'query').write_text('no-match')
        self.assertFalse(pick('search', tmp, self.server.sock).stderr)
        self.assertFalse((tmp/(victim + '.label')).exists())
        self.assertTrue((tmp/(self.active()[2] + '.label')).exists())
        self.keys(P + b'qw')
        self.keys(P + b'u')
        self.assertEqual(self.active()[2], victim)
        self.assertFalse(self.stack())

    def test_quit_table(self):
        self.tm('split-window', 'cat')
        before = self.panes()
        self.keys(P + b'q')
        self.assertEqual(self.table(), 'close-quit')
        self.keys(b'\x1b')
        self.wait(lambda: self.table() == 'root')
        self.keys(P + b'qj')
        self.assertEqual(self.table(), 'root')
        self.assertEqual(self.panes(), before)
        self.keys(P + b'qq')
        self.assertEqual(len(self.panes()), 1)
        self.tm('new-session', '-ds', 'other', 'cat')
        self.keys(P + b'qs')
        self.assertEqual(self.tm('list-sessions', '-F', '#S'), 'other')

    def test_linked_and_shared(self):
        self.tm('new-session', '-ds', 'other', 'cat')
        self.tm('new-window', 'cat')
        self.tm('link-window', '-s', self.active()[1], '-t', 'other:')
        before = self.panes()
        self.keys(P + b'c')
        self.assertFalse(self.stack())
        self.assertEqual(before, self.panes())
        self.tm('new-window', 'cat')
        self.server.attach('main')
        self.keys(P + b'c')
        self.assertFalse(self.stack())


if __name__ == '__main__':
    unittest.main(verbosity=2)
