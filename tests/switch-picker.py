#!/usr/bin/env python3
"""Run: python3 -B tests/switch-picker.py. Real tmux and fzf, private z history."""
import os
import time
import unittest

from harness import Server


class SwitchPicker(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.addCleanup(self.server.stop)
        self.home = self.server.home
        self.tm = self.server.tmux
        self.repo = self.home / "team's projects" / 'app'
        (self.repo / '.git').mkdir(parents=True)
        # Model the local shim: one argument, no -- support, empty on miss.
        shim = self.home / 'zoxide'
        shim.write_text('''#!/bin/sh
printf '%s\\n' "$*" >> "$HOME/queries"
[ "$#" = 2 ] && [ "$1" = query ] || exit 1
case $2 in
    "work app"|mainly) echo "$HOME/team's projects/app" ;;
    stale) echo "$HOME/missing" ;;
    -l) echo "$HOME/team's projects/app" ;;
esac
''')
        shim.chmod(0o755)
        self.server.env['PATH'] = f"{self.home}:{self.server.env['PATH']}"
        self.fd = self.server.start()
        original = self.home / 'original'
        original.mkdir()
        self.tm('new-window', '-c', str(original), '-n', 'mainly')

    def pick(self, query, expected, key=b'\r', *, no_match=False):
        os.write(self.fd, b'\0\0')  # prefix C-Space
        output = b''
        deadline = time.monotonic() + 3
        while b'Enter: jump' not in output and time.monotonic() < deadline:
            output += self.server.read(self.fd, .03)
        self.assertIn(b'Enter: jump', output)
        os.write(self.fd, query.encode())
        # fzf filters asynchronously. Don't accept the previous selection
        # before the no-match count has reached the terminal.
        if no_match:
            output = b''
            while b'0/2' not in output and time.monotonic() < deadline:
                output += self.server.read(self.fd, .03)
            self.assertIn(b'0/2', output)
        os.write(self.fd, key)
        while time.monotonic() < deadline:
            self.server.read(self.fd, .03)
            if self.tm('list-clients', '-F', '#{session_name}') == expected:
                return
        self.fail(f'Picker did not switch to {expected}')

    def test_enter_starts_in_repo_and_splits_at_client_width(self):
        self.tm('set', '-g', 'default-command', '')
        self.tm('set', '-g', '@auto-pane-right-threshold', '100')  # client 120, detached 80
        self.tm('set', '-g', '@auto-pane-right-width', '70')
        self.pick('work app', 'work app', no_match=True)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if self.tm('show', '-qv', '@lazygit-split-done') == '1':
                break
            self.server.read(self.fd, .03)
        self.assertEqual(self.tm('list-panes', '-F', '#{pane_start_path}').splitlines(),
                         [str(self.repo)] * 2)
        self.assertEqual((self.home / 'queries').read_text(), 'query work app\n')

    def test_force_create_then_jump_without_querying_again(self):
        self.pick('mainly', 'mainly', b'\0')
        self.assertEqual(self.tm('display', '-p', '#{pane_start_path}'), str(self.repo))
        self.pick('main:', 'main')
        self.assertEqual((self.home / 'queries').read_text(), 'query mainly\n')

    def test_misses_and_options_start_at_home(self):
        for name in ('unknown', 'stale', '-l'):
            self.pick(name, name, b'\0')
            self.assertEqual(self.tm('display', '-p', '#{pane_start_path}'), str(self.home))
        self.assertEqual((self.home / 'queries').read_text(), 'query unknown\nquery stale\n')


if __name__ == '__main__':
    unittest.main()
