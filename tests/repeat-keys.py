"""Resize-repeat exit rules and window keys, driven by real key bytes on a private server."""
import os
import time
import unittest

from harness import Server

P = b'\x00'  # C-Space
UP, DOWN, RIGHT, LEFT = b'\x1b[A', b'\x1b[B', b'\x1b[C', b'\x1b[D'


class RepeatKeys(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.addCleanup(self.server.stop)
        self.fd = self.server.start()
        self.tm = self.server.tmux
        self.assertEqual(self.tm('show', '-gv', 'repeat-time'), '500')

    def keys(self, data, wait=.05):
        os.write(self.fd, data)
        self.server.read(self.fd, .001)
        end = time.monotonic() + wait
        while (left := end - time.monotonic()) > 0:
            self.server.read(self.fd, left)

    def table(self):
        return self.tm('list-clients', '-F', '#{client_key_table}')

    def enter(self, key):
        self.keys(P)
        self.keys(key)

    def hold(self, key, seconds):
        """Press key continuously; return when resize-repeat was left, or None."""
        start = time.monotonic()
        while (now := time.monotonic() - start) < seconds:
            if self.table() != 'resize-repeat':
                return now
            self.keys(key, .03)
        return None

    def test_single_pane_leaves_at_once(self):
        for key in (UP, LEFT, b',', b'='):
            self.enter(key)
            self.assertEqual(self.table(), 'root', key)
        self.keys(b'z')
        self.assertEqual(self.tm('capture-pane', '-p').strip(), 'z')

    def test_dead_axis_leaves_after_one_repeat_time(self):
        for split, key in (('-h', UP), ('-h', b'-'), ('-v', LEFT), ('-v', b'.')):
            self.tm('split-window', split, 'cat')
            self.enter(key)
            left = self.hold(key, 1.5)
            self.assertIsNotNone(left, (split, key))
            self.assertGreater(left, .25)
            self.tm('kill-pane')

    def test_live_axis_keeps_repeating(self):
        self.tm('split-window', '-h', 'cat')
        self.enter(RIGHT)
        self.assertIsNone(self.hold(RIGHT, 2.5))  # long since at minimum width
        self.assertEqual(self.tm('display', '-p', '#{pane_width}'), '1')

    def test_alternating_axes_never_drops(self):
        self.tm('split-window', '-h', 'cat')
        self.enter(LEFT)
        for _ in range(7):
            self.keys(UP, .12)
            self.assertEqual(self.table(), 'resize-repeat')
            self.keys(LEFT, .12)
            self.assertEqual(self.table(), 'resize-repeat')

    def test_stale_timer_does_not_cut_a_new_streak(self):
        self.tm('split-window', '-h', 'cat')
        self.enter(UP)
        self.keys(b'', .25)
        self.keys(LEFT, .02)
        self.keys(UP, .33)
        self.assertEqual(self.table(), 'resize-repeat')

    def test_alt_n_p_reach_the_app_and_prefix_moves_windows(self):
        first = self.tm('display', '-p', '#{window_id}')
        second = self.tm('new-window', '-P', '-F', '#{window_id}', 'cat -v')
        current = lambda: self.tm('display', '-p', '#{window_id}')
        self.keys(b'\x1bn\x1bp\r', .2)
        self.assertEqual(current(), second)
        self.assertIn('^[n^[p', self.tm('capture-pane', '-p'))
        self.keys(b'\x1b[9;5u')
        self.assertEqual(current(), first)
        self.keys(b'\x1b[9;6u')
        self.assertEqual(current(), second)
        self.enter(b'\x1bp')
        self.assertEqual(self.table(), 'swap-repeat')
        self.assertEqual(self.tm('list-windows', '-F', '#{window_id}').splitlines(), [second, first])

    def test_prefix_ctrl_tab_moves_windows(self):
        first = self.tm('display', '-p', '#{window_id}')
        second = self.tm('new-window', '-P', '-F', '#{window_id}', 'cat -v')
        order = lambda: self.tm('list-windows', '-F', '#{window_id}').splitlines()
        self.enter(b'\x1b[9;6u')                      # C-Space, then the encoder's C-BTab
        self.assertEqual(self.table(), 'swap-repeat')
        self.assertEqual(order(), [second, first])
        self.keys(b'\x1b[9;5u', .3)                   # keep turning: C-Tab repeats inside the table
        self.assertEqual(order(), [first, second])

    def test_reload_replaces_old_bindings(self):
        self.tm('bind-key', '-n', 'M-n', 'select-window', '-n')
        self.tm('bind-key', '-r', '-n', 'M-p', 'select-window', '-p')
        self.tm('bind-key', '-r', '-T', 'resize-repeat', 'Up', 'resize-pane', '-U', '2')
        for _ in range(2):
            self.tm('source-file', self.server.config)
        root = [line.split()[line.split().index('root') + 1]
                for line in self.tm('list-keys', '-T', 'root').splitlines()]
        self.assertFalse({'M-n', 'M-p'} & set(root))
        self.assertTrue({'C-Tab', 'C-BTab'} <= set(root))
        self.enter(UP)
        self.assertEqual(self.table(), 'root')


if __name__ == '__main__':
    unittest.main()
