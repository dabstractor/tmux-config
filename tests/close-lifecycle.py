#!/usr/bin/env python3
"""tmux-soft-close as this config installs it. Run: python3 -B tests/close-lifecycle.py.

All input goes to private PTYs. The lifecycle itself is the plugin's own suite; what is
checked here is the wiring: keys and timers as declared, the quit table, status fields,
pickers, and the handover from this config's former built-in helper."""
import os
import re
import shlex
import subprocess
import time
import unittest

from harness import ROOT, Server

P = b'\0'  # terminal Ctrl+Space
KEYS = {'c': 'pane', 'C-c': 'window', 'C-w': 'window', 'C': 'session', 'u': 'undo', 'q': 'quick'}
LEGACY_OPTIONS = ['@close_grace_pane', '@close_grace_window', '@close_grace_session', '@close_quick_window',
                  '@close_heads', '@close_commit_clients', '@close_undo_clients', '@close_undo_window_clients',
                  '@close_pending', '@close_stack', '@close_clock']
LEGACY_HOOK = 'client-session-changed[901] run-shell -C "set-option -u -t #{q:hook_session} @tmux_close_pending"'


def command(tm, table, key):
    """The command behind one key of a table; '' when the key is unbound."""
    try:
        return tm('list-keys', '-T', table, '-F', '#{key_command}', key)
    except RuntimeError:
        return ''


class Close(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.addCleanup(self.server.stop)
        self.tm = self.server.tmux
        self.seen = bytearray()
        self.fd = self.server.start()
        self.fds = [self.fd]
        self.mine = self.client()

    # ── input and observation ────────────────────────────────────────────────

    def drain(self, duration):
        """What any client's screen gained over a moment. Everything shown is kept."""
        data = b''.join(self.server.read(fd, duration) for fd in self.fds)
        self.seen.extend(data)
        return data

    def mark(self):
        return len(self.seen)

    def since(self, mark, duration=.5):
        """Read a moment more, then everything the screens have shown since the mark."""
        self.drain(duration)
        return bytes(self.seen[mark:])

    def wait(self, condition, timeout=4):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            if condition():
                return
            self.drain(.025)
        state = ' | '.join([str(self.fields()), str(self.panes()),
                            self.tm('list-sessions', '-F', '#{session_id}|#{@soft-close-pending}'
                                    '|#{@soft-close-holding}|#{session_name}').replace('\n', ' ')])
        self.fail('condition timed out: ' + state + ' :: ' + self.tm('show-messages')[-700:])

    def client(self, session=None):
        """One client: the one attached to a session, else the first attached."""
        args = ('-t', session + ':') if session else ()
        return self.tm('list-clients', *args, '-F', '#{client_name}').splitlines()[0]

    def tables(self):
        """client name -> key table."""
        return dict(line.split() for line in
                    self.tm('list-clients', '-F', '#{client_name} #{client_key_table}').splitlines())

    def fields(self, client=None):
        """count | kind | seconds | quick | status, read the way the status line reads them."""
        scope = ('-c', client) if client else ()
        return self.tm('display-message', '-p', *scope, '-F',
                       '#{E:@soft-close-count}|#{E:@soft-close-kind}|#{E:@soft-close-seconds}'
                       '|#{E:@soft-close-quick}|#{E:@soft-close-status}').split('|')

    def count(self, client=None):
        # Unset until the first close on a server: never a positive match (the plugin's rule).
        return int(self.fields(client)[0] or 0)

    def panes(self):
        """pane id -> pid, over every session."""
        return dict(line.split() for line in
                    self.tm('list-panes', '-a', '-F', '#{pane_id} #{pane_pid}').splitlines())

    def panes_of(self, session):
        return self.tm('list-panes', '-t', session + ':', '-F', '#{pane_id}').split()

    def windows_of(self, session):
        return self.tm('list-windows', '-t', session + ':', '-F', '#{window_id}').split()

    def sessions(self):
        return self.tm('list-sessions', '-F', '#{session_name}').split()

    def holder(self):
        """The plugin's holding session while it holds work: (id, name), or None."""
        rows = [line.split('|') for line in self.tm(
            'list-sessions', '-F', '#{session_id}|#{@soft-close-pending}|#{@soft-close-holding}'
            '|#{session_name}').splitlines()]
        rows = [row for row in rows if row[1] or row[2]]
        self.assertLessEqual(len(rows), 1)
        return (rows[0][0], rows[0][3]) if rows else None

    def command(self, table, key):
        return command(self.tm, table, key)

    def owner(self, key):
        try:
            return self.tm('list-keys', '-T', 'prefix', '-F', '#{key_note}', key)
        except RuntimeError:
            return ''

    def visit_hooks(self):
        return [line for line in self.tm('show-hooks', '-g', 'client-session-changed').splitlines()
                if 'soft-close.py' in line and ' visit ' in line]

    def counter(self, select=True):
        """A pane of main running a counter. Closing it must keep the counter's process alive."""
        pane = self.tm('split-window', '-d', '-t', 'main:', '-P', '-F', '#{pane_id}',
                       "sh -c 'i=0; while :; do i=$((i+1)); echo $i; sleep 0.2; done'")
        if select:
            self.tm('select-pane', '-t', pane)
        return pane

    def progress(self, pane):
        lines = [line for line in self.tm('capture-pane', '-p', '-t', pane).splitlines() if line.strip()]
        return int(lines[-1]) if lines else 0

    def soft_close(self, key=b'c'):
        old = self.count()
        self.keys(P + key, 0)
        self.wait(lambda: self.count() == old + 1)
        self.assertEqual(self.tables()[self.mine], 'root')

    def undo(self):
        self.keys(P + b'u', 0)
        self.wait(lambda: self.count() == 0)

    def keys(self, data, delay=.15):
        os.write(self.fd, data)
        return self.drain(delay)

    def legacy(self, *bindings):
        """Prefix keys wired to the old helper, as this config used to wire them."""
        helper = self.server.home / '.config/tmux' / 'scripts' / 'soft-close.py'
        for key, argument in bindings:
            self.tm('bind', key, 'run-shell', '%s %s' % (helper, argument))
        return str(helper)

    def old_server(self):
        """A server as this config left it before the plugin: the old helper on the close
        keys, with its hook and options, next to entries that were never this config's."""
        server = Server(soft_close=False)
        self.addCleanup(server.stop)
        self.server, self.tm, self.fd = server, server.tmux, server.start()
        self.fds = [self.fd]
        self.mine = self.client()
        self.tm('set-hook', '-g', 'client-session-changed[901]',
                'run-shell -C "set-option -u -t #{q:hook_session} @tmux_close_pending"')
        self.tm('set-hook', '-g', 'client-session-changed[7]', 'run-shell -b /bin/true')
        self.tm('set', '-g', '@close_stack', '[]', ';', 'set', '-g', '@close_heads', '',
                ';', 'set', '-g', '@close_clock', 'stale', ';', 'set', '-g', '@close_grace_pane', '12',
                ';', 'set', '-g', '@close_mystery', 'keep')
        return self.legacy(('c', 'close #{q:socket_path} pane #{q:pane_id} #{q:client_name}'),
                           ('C', 'close #{q:socket_path} session #{q:session_id} #{q:client_name}'),
                           ('u', 'undo #{q:socket_path} #{q:client_name} _#{q:@close_heads}'))

    # ── what the config installs ─────────────────────────────────────────────

    def test_cold_server_takes_exactly_the_declared_keys(self):
        for key, kind in KEYS.items():
            command = self.command('prefix', key)
            self.assertEqual(self.owner(key), 'soft-close:' + kind)
            self.assertIn('tmux-soft-close/scripts/soft-close.py --socket', command)
            self.assertIn(' %s #{q:socket_path} #{client_pid} #{client_created} #{q:client_tty} ' % kind,
                          command)
            self.assertTrue(command.endswith("' #{q:session_id} #{q:window_id} #{q:pane_id}\""), command)
        # Native neighbours are not this plugin's.
        for key in 'x & Space'.split():
            self.assertNotIn('soft-close', self.command('prefix', key))
        self.assertIn('confirm-before', self.command('prefix', 'x'))
        self.assertEqual(self.command('prefix', 'Space'), 'display-panes')
        # One visit hook, no slot of the old helper, its neighbor kept.
        self.assertEqual(len(self.visit_hooks()), 1)
        hooks = self.tm('show-hooks', '-g', 'client-session-changed')
        self.assertNotIn('client-session-changed[901]', hooks)
        self.assertTrue(any('lazygit-split-done' in line for line in hooks.splitlines()), hooks)
        # The quit table is this config's: five keys, unchanged by the plugin.
        table = {match.group(1): match.group(2).strip() for match in
                 (re.match(r'bind-key\s+-T close-quit (\S+) (.*)', line)
                  for line in self.tm('list-keys', '-T', 'close-quit').splitlines())}
        self.assertEqual(sorted(table), ['Any', 'Escape', 'q', 's', 'w'])
        self.assertEqual([table[k] for k in 'qws'], ['kill-pane', 'kill-window', 'kill-session'])
        self.assertIn('"quit cancelled"', table['Escape'])
        # Declared timers; nothing left of the old helper's options.
        for name, value in [('grace-pane', '12'), ('grace-window', '15'), ('grace-session', '30'),
                            ('quick-window', '5'), ('otherwise-table', 'close-quit')]:
            self.assertEqual(self.tm('show-options', '-gqv', '@soft-close-' + name), value)
        self.assertEqual(self.tm('show-options', '-gqv', '@spyglass-close-command'), '')
        for name in LEGACY_OPTIONS:
            self.assertEqual(self.tm('show-options', '-gqv', name), '')
        # Status fragments are templates read per client.
        right = self.tm('show', '-gv', '@tubular_status_right_text')
        self.assertIn('#{?#{E:@soft-close-count},', right)
        self.assertIn('#{?#{E:@soft-close-quick},', right)
        self.assertNotIn('@close_', right)
        self.assertEqual(self.tm('show', '-gv', '@tubular_state_color'),
                         '#{?#{==:#{E:@soft-close-kind},window},#678b86,'
                         '#{?#{==:#{E:@soft-close-kind},pane},#6e9690,}}')
        self.assertIn(self.fields()[0], ('', '0'))  # nothing pending shows nothing
        self.assertNotIn(b'not loaded', self.drain(.5))

    def test_three_reloads_change_nothing(self):
        def snapshot():
            hooks = self.tm('show-hooks', '-g').splitlines()
            options = self.tm('show', '-g').splitlines()
            return (self.tm('list-keys'),
                    sorted(line for line in hooks + options if 'soft-close' in line or 'soft_close' in line))
        before = snapshot()
        for _ in range(3):
            self.server.reload()
            self.drain(.2)
        self.assertEqual(snapshot(), before)
        self.assertEqual(len(self.visit_hooks()), 1)
        self.assertNotIn(b'not loaded', self.drain(.3))

    def test_disabling_every_key_unbinds_and_re_enabling_binds(self):
        # Blank keys, then the plugin's entry point alone (TPM's part), unbinds it; the next
        # reload of this config re-declares the keys and binds it again.
        for name in 'pane-key window-key session-key undo-key quick-key otherwise-table'.split():
            self.tm('set', '-g', '@soft-close-' + name, '')
        self.tm('run-shell', str(self.server.home / '.config/tmux/plugins/tmux-soft-close/soft_close.tmux'))
        for key in KEYS:
            self.assertEqual(self.owner(key), '')
        self.assertEqual(self.visit_hooks(), [])
        self.assertNotIn('--socket', self.tm('list-keys'))
        self.server.reload()
        for key, kind in KEYS.items():
            self.assertEqual(self.owner(key), 'soft-close:' + kind)
        self.assertEqual(len(self.visit_hooks()), 1)

    # ── closing, undoing, timers ─────────────────────────────────────────────

    def test_pane_close_and_undo_keep_the_process(self):
        pane = self.counter()
        pid, progress = self.panes()[pane], self.progress(pane)
        mark = self.mark()
        self.soft_close()
        self.assertNotIn(pane, self.panes_of('main'))
        self.assertEqual(self.panes()[pane], pid)
        held = self.holder()
        self.assertTrue(held[1].startswith('__soft_close_'), held)
        count, kind, seconds, quick, status = self.fields()
        self.assertEqual((count, kind, quick), ('1', 'pane', '1'))  # quick for five seconds
        self.assertTrue(1 <= int(seconds) <= 12, seconds)           # this config's pane timer
        self.assertEqual(status, '1 pending · pane %ss' % seconds)
        self.assertIn(b'to undo', self.since(mark))
        mark = self.mark()
        self.undo()
        self.wait(lambda: pane in self.panes_of('main'))
        self.assertEqual(self.panes()[pane], pid)
        self.wait(lambda: self.progress(pane) > progress)
        self.assertIn(b'Restored', self.since(mark))
        self.wait(lambda: self.holder() is None)

    def test_promotion_and_timers(self):
        other = self.tm('new-window', '-d', '-t', 'main:', '-P', '-F', '#{window_id}', 'cat')
        # A window's last pane closes as its window.
        window = self.tm('display-message', '-p', '#{window_id}')
        self.soft_close()
        count, kind, seconds = self.fields()[:3]
        self.assertEqual((count, kind), ('1', 'window'))
        self.assertTrue(1 <= int(seconds) <= 15, seconds)
        self.assertNotIn(window, self.windows_of('main'))
        self.undo()
        self.wait(lambda: window in self.windows_of('main'))
        # The last window closes as the session: really closed, the client lands elsewhere.
        self.soft_close(b'C')
        count, kind, seconds = self.fields()[:3]
        self.assertEqual((count, kind), ('1', 'session'))
        self.assertTrue(1 <= int(seconds) <= 30, seconds)
        self.assertNotIn('main', self.sessions())
        landing = self.tm('display-message', '-c', self.client(), '-p', '#{session_name}')
        self.assertNotEqual(landing, 'main')
        self.undo()
        self.wait(lambda: 'main' in self.sessions() and self.count() == 0)
        self.wait(lambda: set(self.windows_of('main')) == {window, other})
        self.wait(lambda: landing not in self.sessions())

    def test_ordinary_input_reaches_the_pane_while_work_is_pending(self):
        self.counter()  # the active pane; the window's other pane still runs cat
        self.soft_close()
        self.assertIn(b'hello', self.keys(b'hello', .3))
        self.assertEqual(self.count(), 1)

    def wake(self, fd):
        """tmux expands client formats for the most recently active client: make this one it."""
        os.write(fd, b' ')
        self.drain(.15)

    def undo(self):
        self.keys(P + b'u', 0)
        self.wait(lambda: self.count() == 0)
        self.drain(.3)  # let the restore finish: a key caught mid-undo is a stale snapshot

    def status_hint(self):
        """This config's status-right text, without its #() commands, rendered for the active client."""
        text = re.sub(r'#\([^)]*\)', '', self.tm('show', '-gv', '@tubular_status_right_text'))
        return self.tm('display-message', '-p', '-F', text)

    def test_each_client_shows_only_its_own_closes(self):
        self.tm('new-session', '-d', '-s', 'other', 'cat')
        self.fds.append(self.server.attach('other'))
        self.drain(.3)
        self.counter()
        mark = self.mark()
        self.soft_close()
        # Each client's own status line tells the two apart.
        self.assertEqual(self.fields()[:2], ['1', 'pane'])
        self.assertIn(b'pending', self.since(mark))
        self.assertIn('P u', self.status_hint())
        self.assertIn('P q', self.status_hint())  # the quick commit window is open
        self.wake(self.fds[1])
        self.assertEqual(self.fields()[:2], ['0', ''])
        self.assertNotIn('P u', self.status_hint())
        self.assertNotIn('P q', self.status_hint())
        # The other client's undo key is not a way into this stack.
        mark = self.mark()
        os.write(self.fds[1], P + b'u')
        self.assertIn(b'Nothing to undo', self.since(mark))
        self.wake(self.fd)
        self.assertEqual(self.fields()[0], '1')
        self.undo()
        self.assertEqual(self.fields()[0], '0')
        self.wake(self.fds[1])
        self.assertEqual(self.fields()[0], '0')

    def test_reload_grants_no_fresh_grace(self):
        pane = self.counter()
        pid = self.panes()[pane]
        self.soft_close()
        seconds = int(self.fields()[2])
        self.server.reload()
        self.drain(.2)
        self.assertEqual(self.fields()[:2], ['1', 'pane'])
        self.assertLessEqual(int(self.fields()[2]), seconds)
        self.assertEqual(len(self.visit_hooks()), 1)
        self.undo()
        self.wait(lambda: pane in self.panes_of('main'))
        self.assertEqual(self.panes()[pane], pid)

    # ── commit and the quit table ────────────────────────────────────────────

    def test_quick_commit_then_handoff_to_the_quit_table(self):
        pane = self.counter()
        mark = self.mark()
        self.soft_close()
        self.keys(P + b'q', 0)
        self.wait(lambda: self.count() == 0)
        self.assertNotIn(pane, self.panes())  # destroyed, its process with it
        self.assertIn(b'Committed', self.since(mark))
        # After the five seconds, q commits nothing. It hands the client to the quit table,
        # where nothing happens until a second key: Escape takes it back out.
        pane = self.counter()
        self.soft_close()
        self.wait(lambda: self.fields()[3] == '0', timeout=7)
        mark = self.mark()
        self.keys(P + b'q', 0)
        self.wait(lambda: self.tables()[self.client()] == 'close-quit')
        self.assertEqual(self.count(), 1)
        self.assertIn(pane, self.panes())
        self.keys(b'\x1b', .3)
        self.assertEqual(self.tables()[self.client()], 'root')
        self.assertIn(b'quit cancelled', self.since(mark))
        self.assertEqual(self.count(), 1)
        self.undo()
        # With nothing pending, q goes straight to the table. Any other key cancels too.
        def quit_table():
            self.keys(P + b'q', 0)
            self.wait(lambda: self.tables()[self.client()] == 'close-quit')
        before = self.panes()
        quit_table()
        self.assertEqual(self.panes(), before)  # nothing happens before a second key
        self.keys(b'j', .3)  # any other key cancels
        self.assertEqual(self.tables()[self.client()], 'root')
        self.assertEqual(self.panes(), before)
        quit_table()
        self.keys(b'q', .3)
        self.assertEqual(len(self.panes()), len(before) - 1)
        self.tm('new-session', '-d', '-s', 'other', 'cat')
        quit_table()
        self.keys(b's', .3)
        self.assertEqual(self.sessions(), ['other'])

    # ── everything else that closes or lists work ────────────────────────────

    def test_pickers_hide_parked_work(self):
        self.counter()
        self.soft_close()
        held = self.holder()[0]
        shown = self.tm('list-sessions', '-f', '#{==:#{@soft-close-pending},}', '-F', '#{session_id}').split()
        self.assertNotIn(held, shown)
        self.assertIn('$0', shown)
        for key in 'w W M-w S "'.split():
            self.assertIn('#{==:#{@soft-close-pending},}', self.command('prefix', key))
        listing = subprocess.run([str(ROOT / 'scripts/switch-or-new.sh'), 'panes', self.server.sock],
                                 env=self.server.env, capture_output=True, text=True, timeout=10).stdout
        self.assertNotIn(held, listing)
        script = (ROOT / 'scripts/switch-or-new.sh').read_text()
        self.assertNotIn('@tmux_close_pending', script)
        self.assertEqual(script.count('#{==:#{@soft-close-pending},}'), 2)

    def test_the_picker_can_run_the_pane_binding_for_another_pane(self):
        # tmux-spyglass puts its client on the picked pane, runs the command behind prefix+c
        # as expanded for that client and pane, then looks back.
        pane = self.counter(select=False)
        pid = self.panes()[pane]
        client = self.client()
        target = self.tm('display-message', '-t', pane, '-p', '#{session_id}:#{window_id}.#{pane_id}')
        self.tm('switch-client', '-c', client, '-Z', '-t', target)
        self.drain(.2)
        binding = shlex.split(self.command('prefix', 'c'))
        self.assertEqual(binding[0], 'run-shell')
        expanded = self.tm('display-message', '-p', '-c', client, '-t', target, binding[1])
        self.assertNotIn('#{', expanded)
        subprocess.run(['/bin/sh', '-c', expanded], env=self.server.env, check=True,
                       capture_output=True, timeout=15)
        self.wait(lambda: self.count() == 1)
        self.assertEqual(self.panes()[pane], pid)
        self.undo()
        self.wait(lambda: pane in self.panes_of('main'))
        self.assertEqual(self.panes()[pane], pid)

    # ── handover from this config's former built-in helper ───────────────────

    def test_idle_leftovers_of_the_old_helper_are_retired(self):
        helper = self.old_server()
        self.server.install_plugin()
        self.server.reload()
        self.assertNotIn(b'postponed', self.drain(.4))
        for key, kind in KEYS.items():
            self.assertEqual(self.owner(key), 'soft-close:' + kind)
        self.assertNotIn(helper, self.tm('list-keys'))
        hooks = self.tm('show-hooks', '-g', 'client-session-changed')
        self.assertNotIn('client-session-changed[901]', hooks)
        self.assertIn('client-session-changed[7] run-shell -b /bin/true', hooks)
        self.assertTrue(any('lazygit-split-done' in line for line in hooks.splitlines()), hooks)
        for name in LEGACY_OPTIONS:
            self.assertEqual(self.tm('show-options', '-gqv', name), '')
        self.assertEqual(self.tm('show-options', '-gqv', '@close_mystery'), 'keep')
        self.assertEqual(len(self.visit_hooks()), 1)

    def test_postponed_while_the_old_helper_still_holds_work(self):
        helper = self.old_server()
        pane = self.counter()
        pid = self.panes()[pane]
        subprocess.run(['python3', '-B', helper, 'close', self.server.sock, 'pane', pane, self.client()],
                       env=self.server.env, capture_output=True, timeout=15)
        self.wait(lambda: pane not in self.panes_of('main'))
        stack = self.tm('show-options', '-gqv', '@close_stack')
        # A reload with that work pending leaves it with the helper that parked it.
        self.server.install_plugin()
        self.server.reload()
        self.assertIn(b'tmux-soft-close: postponed', self.drain(.6))
        for key in 'c C u'.split():
            self.assertNotIn('--socket', self.command('prefix', key))
        self.assertIn(helper, self.command('prefix', 'u'))
        self.assertEqual(self.tm('show-options', '-gqv', '@close_stack'), stack)
        self.assertEqual(self.tm('show-options', '-gqv', '@soft-close-pane-key'), '')
        self.assertIn(LEGACY_HOOK, self.tm('show-hooks', '-g', 'client-session-changed'))
        self.assertEqual(len(self.visit_hooks()), 0)
        # The helper's own undo key still works, and the next reload hands over.
        self.keys(P + b'u', 0)
        self.wait(lambda: pane in self.panes_of('main'))
        self.assertEqual(self.panes()[pane], pid)
        self.server.reload()
        for key, kind in KEYS.items():
            self.assertEqual(self.owner(key), 'soft-close:' + kind)
        self.assertNotIn(LEGACY_HOOK, self.tm('show-hooks', '-g', 'client-session-changed'))
        self.assertEqual(self.count(), 0)

    def test_without_the_plugin_the_old_helper_stays_whole(self):
        """A machine without the plugin checkout keeps the helper its keys still run."""
        helper = self.old_server()
        self.server.reload()
        self.assertIn(b'tmux-soft-close: not loaded', self.drain(.6))
        self.assertIn(helper, self.command('prefix', 'c'))
        for key in KEYS:
            self.assertNotIn('--socket', self.command('prefix', key))
        self.assertIn(LEGACY_HOOK, self.tm('show-hooks', '-g', 'client-session-changed'))
        self.assertEqual(self.tm('show-options', '-gqv', '@close_clock'), 'stale')
        self.assertEqual(self.tm('show-options', '-gqv', '@close_grace_pane'), '12')
        self.assertEqual(len(self.visit_hooks()), 0)
        # No native kill stands in for the plugin.
        for key in 'C-c C-w q'.split():
            self.assertNotIn('kill', self.command('prefix', key))
        self.assertEqual(len(self.tm('list-keys', '-T', 'close-quit').splitlines()), 5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
