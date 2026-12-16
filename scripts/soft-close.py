#!/usr/bin/env python3
"""Live close/undo for tmux 3.8. No on-disk state, permanent key grabs or daemon.

Each closed pane/window gets a detached session of its own. Its last window
leaving automatically disposes of that session. A closed session stays put.
Only an unattached, token-marked, unchanged set of PTYs may expire. A single
short-lived clock per server handles deadlines; it never remembers kill targets
across ticks. State and the clock generation die with the tmux server.
"""
import fcntl
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

SCRIPT = Path(__file__).resolve()
MARK = '@tmux_close_pending'
STACK = '@close_stack'
CLOCK = '@close_clock'
GRACE = {'pane': 15, 'window': 30, 'session': 60}
PANE = '#{window_id}:#{pane_id}:#{pane_pid}:#{window_linked}:#{pane_floating_flag}'
FINGERPRINT = '#{W:#{P:' + PANE + '/}}'


class Tmux:
    def __init__(self, socket):
        self.socket = socket
        self.env = os.environ.copy()
        self.env.pop('TMUX', None)
        self.env.pop('TMUX_PANE', None)

    def __call__(self, *args):
        p = subprocess.run(['tmux', '-N', '-S', self.socket, *args], env=self.env,
                           capture_output=True, text=True, timeout=5)
        if p.returncode:
            raise RuntimeError(p.stderr.strip() or f'{args[0]} failed')
        return p.stdout.rstrip('\n')

    def option(self, name):
        return self('show-options', '-gqv', name)

    def seconds(self, name, default, *, allow_zero=False):
        value = float(self.option(name) or default)
        if not math.isfinite(value) or value < 0 or (not value and not allow_zero):
            raise ValueError(f'invalid duration: {name}')
        return value

    def clients(self):
        rows = self('list-clients', '-F', '#{client_name}\t#{client_pid}\t#{client_key_table}\t#{session_id}\t#{window_id}\t#{pane_id}')
        return {name: fields for name, *fields in (line.split('\t') for line in rows.splitlines())}

    def sessions(self):
        rows = self('list-sessions', '-F', '#{session_id} #{@tmux_close_pending} #{session_attached} #{session_grouped} #{@tmux_close_holding}')
        return {sid: fields for sid, *fields in (line.split(' ') for line in rows.splitlines())}

    def contents(self, sid):
        return self('list-panes', '-s', '-t', sid, '-F', PANE).splitlines()

    def field(self, target, fmt):
        return self('display-message', '-p', '-t', target, fmt)

    def message(self, client, text):
        self('display-message', '-c', client, '-d', '1800', text.replace('#', '##'))


def load(tm):
    return json.loads(tm.option(STACK) or '[]')


def save(tm, stack):
    # Capture each client's visible top at KEY time, before the helper waits
    # for the lock. A concurrent expiry must not redirect Q to the next item.
    heads = {e['owner']: e['token'] for e in stack}
    tm('set', '-g', STACK, json.dumps(stack, separators=(',', ':')), ';',
       'set', '-g', '@close_heads', ','.join(f'{pid}:{tok}' for pid, tok in heads.items()))


def status(tm, stack):
    # No shell evaluated by the renderer. Keep application names literal.
    text = ''
    if stack:
        e = stack[-1]
        left = max(0, math.ceil(e['deadline'] - time.monotonic()))
        label = ''.join(c for c in e['name'] if c.isprintable() and c not in '#%;')[:22]
        text = f"{len(stack)} pending · {e['kind']} {label} {left}s · P u/Q"
    tm('set', '-g', '@close_pending', text)


def available(info, attached='0'):
    return info == ['', attached, '0', '']


def protected(tm, e, sessions):
    info = sessions.get(e['hold'])
    if not info or info[:3] != [e['token'], '0', '0']:
        return False
    try:
        return tm.contents(e['hold']) == e['contents']
    except RuntimeError:
        # The last process may have exited since list-sessions. Don't stop
        # the clock for unrelated entries or guess a replacement target.
        return False


def release(tm, e):
    """An adopted or modified workspace is ordinary work again, not trash."""
    info = tm.sessions().get(e['hold'])
    if info and info[0] == e['token']:
        tm('set', '-u', '-t', e['hold'], MARK)


def destroy(tm, e):
    # Recheck attachment and token inside the server. Target only the recorded
    # object, never whichever window happens to be active in the holder.
    fingerprint = '/'.join(e['contents']) + '/'
    guard = ('#{&&:#{==:#{@tmux_close_pending},' + e['token'] + '},'
             '#{==:#{session_attached},0},#{==:#{session_grouped},0},'
             '#{==:' + FINGERPRINT + ',' + fingerprint + '}}')
    tm('if-shell', '-F', '-t', e['hold'] + ':', guard,
       f"kill-{e['kind']} -t {e['id']}")


def disarm(tm, e):
    current = tm.clients().get(e['client'])
    if current and current[:2] == [e['owner'], 'close-quick']:
        tm('switch-client', '-c', e['client'], '-T', 'root')
    e['quick'] = 0


def tick(tm, generation):
    if tm.option(CLOCK) != generation:
        return 0
    stack = load(tm)
    sessions = tm.sessions()
    now = time.monotonic()
    delay = 1
    dirty = False
    for e in stack.copy():
        valid = protected(tm, e, sessions)
        if e['quick']:
            if not valid or now >= min(e['quick'], e['deadline']):
                disarm(tm, e)
                dirty = True
            else:
                delay = min(delay, e['quick'] - now)
        if not valid or now >= e['deadline']:
            if valid:
                destroy(tm, e)
            release(tm, e)
            stack.remove(e)
            dirty = True
        else:
            delay = min(delay, e['deadline'] - now)
    if dirty:
        save(tm, stack)
    status(tm, stack)
    if not stack:
        tm('set', '-gu', CLOCK)
        return 0
    return delay


def start_clock(tm):
    # Re-arm on each close so even a shortened grace period is noticed at
    # once. Previous generation exits on its next tick without changing state.
    generation = secrets.token_hex(12)
    tm('set', '-g', CLOCK, generation)
    subprocess.Popen([sys.executable, str(SCRIPT), 'clock', tm.socket, generation],
                     env=tm.env, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def park(tm, e, windows, panes):
    sid, wid, target = e['origin'], e['window'], e['id']
    if e['kind'] == 'pane':
        e['layout'] = tm.field(wid, '#{window_layout}')
        e['zoom'] = tm.field(wid, '#{window_zoomed_flag}') == '1'
        e['panes'] = panes
        e['name'] = tm.field(target, '#{pane_current_command}')
    else:
        e['name'] = tm.field(wid, '#{window_name}')
        e['following'] = windows[windows.index(wid) + 1:]

    # Noninteractive placeholder with a known ID, not a real login shell.
    hold, placeholder = tm('new-session', '-dP', '-F', '#{session_id} #{pane_id}',
                           '-s', '__close_' + e['token'][:10], '-c', '/',
                           'exec sleep 15').split()
    e['hold'] = hold
    try:
        if e['kind'] == 'pane':
            tm('break-pane', '-d', '-s', target, '-t', hold + ':')
        else:
            tm('move-window', '-d', '-s', f'{sid}:{wid}', '-t', hold + ':')
    finally:
        tm('kill-pane', '-t', placeholder)
    if e['kind'] == 'pane':
        e['remaining'] = tm.field(wid, '#{window_layout}')


def close(tm, stack, client, scope, target):
    pid, _, sid, wid, pane = tm.clients()[client]
    sessions = tm.sessions()
    if target != {'pane': pane, 'window': wid, 'session': sid}[scope]:
        raise ValueError('focus changed; not closing')
    if not available(sessions[sid], '1'):
        raise ValueError('shared, grouped or internal workspace; not closing')
    windows = tm('list-windows', '-t', sid, '-F', '#{window_id}').split()
    panes = tm('list-panes', '-t', wid, '-F', '#{pane_id}').split()
    if scope == 'pane' and len(panes) == 1:
        scope = 'window'
    if scope == 'window' and len(windows) == 1:
        scope = 'session'
    target = {'pane': pane, 'window': wid, 'session': sid}[scope]
    before = tm.contents(sid)
    affected = [p for p in before if scope == 'session' or p.startswith(wid + ':')]
    if not affected or any(not p.endswith(':0:0') for p in affected):
        raise ValueError('linked or floating panes; not closing')
    grace = tm.seconds('@close_grace_' + scope, GRACE[scope])
    quick = tm.seconds('@close_quick_window', 3, allow_zero=True)
    e = dict(owner=pid, client=client, token=secrets.token_hex(12), kind=scope,
             id=target, origin=sid, window=wid)
    if scope == 'session':
        e['name'] = tm.field(sid + ':', '#{session_name}')
        e['hold'] = sid
        landing = next((s for s, info in sessions.items() if available(info)), None)
        if not landing:
            landing = tm('new-session', '-dP', '-F', '#{session_id}', '-c', os.path.expanduser('~'))
        tm('switch-client', '-c', client, '-t', landing + ':')
    else:
        park(tm, e, windows, panes)
    e['contents'] = tm.contents(e['hold'])
    # Never start an expiration timer for unrelated or newly added work.
    expected = [p.split(':')[1:] for p in affected if scope != 'pane' or p.split(':')[1] == target]
    if sorted(expected) != sorted(p.split(':')[1:] for p in e['contents']):
        raise ValueError(f"workspace changed; kept live at {e['hold']}")
    # Never cover up a mode already in use on the destination pane, or
    # take over a key sequence that the client has started in the meantime.
    destination = tm.clients().get(client)
    if (not destination or destination[:2] != [pid, 'root']
            or tm.field(destination[4], '#{pane_in_mode}') == '1'):
        quick = 0
    now = time.monotonic()
    for previous in stack:
        if previous['owner'] == pid:
            previous['quick'] = 0
    e.update(deadline=now + grace, quick=now + min(quick, grace) if quick else 0)
    stack.append(e)
    save(tm, stack)
    tm('set', '-t', e['hold'], MARK, e['token'])
    start_clock(tm)
    if quick:
        tm('switch-client', '-c', client, '-T', 'close-quick')
    status(tm, stack)


def restore(tm, e, client):
    sid, wid, target = e['origin'], e['window'], e['id']
    if e['kind'] == 'session':
        tm('switch-client', '-c', client, '-t', sid + ':')
        return
    sessions = tm.sessions()
    current = tm.clients()[client][2]
    if not available(sessions.get(sid), '1' if sid == current else '0'):
        if not available(sessions.get(current), '1'):
            raise ValueError('no safe destination; switch to a private session and retry')
        sid = current
    windows = tm('list-windows', '-t', sid, '-F', '#{window_id}').split()
    unchanged = False
    if e['kind'] == 'window':
        following = next((w for w in e['following'] if w in windows), None)
        dest = ['-b', '-t', f'{sid}:{following}'] if following else ['-t', sid + ':']
        tm('move-window', '-d', '-s', target, *dest)
    elif wid not in windows or tm.field(wid, '#{window_linked}') == '1':
        # The original window was closed too. Keep the pane's new window.
        held = tm.field(target, '#{window_id}')
        tm('move-window', '-d', '-s', held, '-t', sid + ':')
    else:
        panes = tm('list-panes', '-t', wid, '-F', '#{pane_id}').split()
        index = e['panes'].index(target)
        following = next((p for p in e['panes'][index + 1:] if p in panes), None)
        unchanged = tm.field(wid, '#{window_layout}') == e['remaining']
        try:
            tm('join-pane', '-d', *(['-b'] if following else []), '-s', target, '-t', following or panes[-1])
        except RuntimeError:
            tm('join-pane', '-dh', *(['-b'] if following else []), '-s', target, '-t', following or panes[-1])
        if unchanged:
            try:
                tm('select-layout', '-t', wid, e['layout'])
            except RuntimeError:
                pass  # A resize can make the old geometry impossible.
    tm('switch-client', '-c', client, '-Z', '-t', target)
    if e.get('zoom') and unchanged and tm.field(wid, '#{window_zoomed_flag}') == '0':
        tm('resize-pane', '-Z', '-t', target)


def resolve(tm, stack, action, client, heads, quick=False):
    pid = tm.clients()[client][0]
    e = next((item for item in reversed(stack) if item['owner'] == pid), None)
    if not e or (heads is not None and f"{pid}:{e['token']}" not in heads.split(',')):
        tm.message(client, 'No matching pending close')
        return
    now = time.monotonic()
    if quick and now >= e['quick']:
        tm('send-keys', '-t', tm.clients()[client][4], 'Q' if action == 'commit' else 'M-u')
        return
    if now >= e['deadline']:
        tm.message(client, 'Close expired')
        return
    if not protected(tm, e, tm.sessions()):
        tm.message(client, 'Pending work changed or reopened; kept')
    elif action == 'commit':
        destroy(tm, e)
    else:
        restore(tm, e, client)
    release(tm, e)
    stack.remove(e)
    save(tm, stack)
    status(tm, stack)


def main(action, socket, *args):
    tm = Tmux(socket)
    # Lock the installed helper, not a predictable file in /tmp. The lock is
    # held for an entire transition (including tmux calls), never while idle.
    with SCRIPT.open() as lock:
        while True:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if action != 'clock':
                break
            delay = tick(tm, args[0])
            if not delay:
                return
            fcntl.flock(lock, fcntl.LOCK_UN)
            time.sleep(delay)
        if action in ('expire', 'tick-loop'):
            return  # Pre-migration timers have no authority over new work.
        client = args[2] if action == 'close' else args[0]
        try:
            stack = load(tm)
            if action == 'close':
                close(tm, stack, client, *args[:2])
            elif action in ('undo', 'commit'):
                heads = args[1][1:] if args[1].startswith('_') else None
                resolve(tm, stack, action, client, heads, 'quick' in args)
            else:
                raise ValueError('Reload tmux.conf for the new keymap')
        except (RuntimeError, KeyError, ValueError, subprocess.TimeoutExpired) as exc:
            tm.message(client, f'close: {exc}')


if __name__ == '__main__':
    main(*sys.argv[1:])
