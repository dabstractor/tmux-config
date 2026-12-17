#!/usr/bin/env python3
"""Live close/undo for tmux 3.8. No on-disk state, permanent key grabs or daemon.

Park panes and windows in one shared, disposable session. Removing the last
window disposes of the holder automatically. A closed session stays put.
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
WINDOW_PANES = '#{P:' + PANE + '/}'
FINGERPRINT = '#{W:' + WINDOW_PANES + '}'
HOLDER = '__tmux_close_hold__'
HOLD_MARK = '@tmux_close_holding'
SHARED = 'shared-v1'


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
    heads = {e['owner']: e for e in stack}
    # The border follows the item this client can undo, not the global
    # countdown or the shorter commit window. One PID list per scope,
    # so the border can shade pane closes differently from window closes.
    # Delimit whole PIDs. A client with both pending shows the wider scope.
    undo_panes, undo_windows = '', ''
    for pid, e in heads.items():
        if e['kind'] == 'pane':
            undo_panes += f':{pid}:'
        elif e['kind'] == 'window':
            undo_windows += f':{pid}:'
    now = time.monotonic()
    commit = ''.join(f':{pid}:' for pid, e in heads.items() if e['quick'] > now)
    tm('set', '-g', STACK, json.dumps(stack, separators=(',', ':')), ';',
       'set', '-g', '@close_heads', ','.join(f"{pid}:{e['token']}" for pid, e in heads.items()), ';',
       'set', '-g', '@close_commit_clients', commit, ';',
       'set', '-g', '@close_undo_clients', undo_panes + undo_windows, ';',
       'set', '-g', '@close_undo_window_clients', undo_windows)


def status(tm, stack):
    # No shell evaluated by the renderer. Keep application names literal.
    text = ''
    if stack:
        e = stack[-1]
        left = max(0, math.ceil(e['deadline'] - time.monotonic()))
        label = ''.join(c for c in e['name'] if c.isprintable() and c not in '#%;')[:22]
        text = f"{len(stack)} pending · {e['kind']} {label} {left}s · P u"
    tm('set', '-g', '@close_pending', text)


def available(info, attached='0'):
    return info == ['', attached, '0', '']


def protected(tm, e, sessions):
    info = sessions.get(e['hold'])
    if not info or info[:3] != [e.get('hold_token', e['token']), '0', '0']:
        return False
    try:
        contents = tm.contents(e['hold'])
        if 'parked' in e:
            if info[3] != SHARED:
                return False
            contents = [p for p in contents if p.startswith(e['parked'] + ':')]
        return contents == e['contents']
    except RuntimeError:
        # The last process may have exited since list-sessions. Don't stop
        # the clock for unrelated entries or guess a replacement target.
        return False


def release(tm, e):
    """Session closes have individual marks. Never clear a sibling's marker."""
    if 'parked' in e:
        return
    info = tm.sessions().get(e['hold'])
    if info and info[0] == e['token']:
        tm('set', '-u', '-t', e['hold'], MARK)


def destroy(tm, e):
    # Recheck attachment and token inside the server. Target only the recorded
    # object, never whichever window happens to be active in the holder.
    fingerprint = '/'.join(e['contents']) + '/'
    token = e.get('hold_token', e['token'])
    target = e['hold'] + ':' + e.get('parked', '')
    contents = WINDOW_PANES if 'parked' in e else FINGERPRINT
    guard = ('#{&&:#{==:#{@tmux_close_pending},' + token + '},'
             '#{==:#{session_attached},0},#{==:#{session_grouped},0},'
             '#{==:' + contents + ',' + fingerprint + '}}')
    tm('if-shell', '-F', '-t', target, guard,
       f"kill-{e['kind']} -t {e['id']}")


def sweep(tm, stack, retired):
    """Return changed, visited or untracked windows intact. Never kill a holder."""
    sessions = tm.sessions()
    for sid, info in sessions.items():
        if info[3] != SHARED:
            continue
        tracked = {e['parked'] for e in stack if e['hold'] == sid and 'parked' in e}
        windows = tm('list-windows', '-t', sid, '-F', '#{window_id}').split()
        for wid in windows:
            if wid in tracked:
                continue
            origin = next((e['origin'] for e in retired if e.get('parked') == wid), None)
            destinations = [s for s, (pending, _, grouped, holding) in sessions.items()
                            if not pending and not holding and grouped == '0']
            if not destinations:
                # The user removed all normal workspaces. Keep the live work
                # visible rather than deleting it or hiding it indefinitely.
                if not tracked:
                    tm('rename-session', '-t', sid, 'recovered-' + sid[1:], ';',
                       'set', '-u', '-t', sid, MARK, ';', 'set', '-u', '-t', sid, HOLD_MARK)
                break
            dest = origin if origin in destinations else destinations[0]
            if info[1] != '0':
                for client, (_, _, current, active, _) in tm.clients().items():
                    if current == sid and active == wid:
                        tm('switch-client', '-c', client, '-t', dest + ':')
            tm('move-window', '-d', '-s', sid + ':' + wid, '-t', dest + ':')


def tick(tm, generation):
    if tm.option(CLOCK) != generation:
        return 0
    stack = load(tm)
    sessions = tm.sessions()
    now = time.monotonic()
    delay = 1
    dirty = False
    retired = []
    for e in stack.copy():
        valid = protected(tm, e, sessions)
        if e['quick']:
            if not valid or now >= min(e['quick'], e['deadline']):
                e['quick'] = 0
                dirty = True
            else:
                delay = min(delay, e['quick'] - now)
        if not valid or now >= e['deadline']:
            if valid:
                destroy(tm, e)
            release(tm, e)
            stack.remove(e)
            retired.append(e)
            dirty = True
        else:
            delay = min(delay, e['deadline'] - now)
    if dirty or not stack:
        save(tm, stack)
        sweep(tm, stack, retired)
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


def park(tm, e, windows, panes, sessions):
    sid, wid, target = e['origin'], e['window'], e['id']
    if e['kind'] == 'pane':
        e['layout'] = tm.field(wid, '#{window_layout}')
        e['zoom'] = tm.field(wid, '#{window_zoomed_flag}') == '1'
        e['panes'] = panes
        e['name'] = tm.field(target, '#{pane_current_command}')
    else:
        e['name'] = tm.field(wid, '#{window_name}')
        e['following'] = windows[windows.index(wid) + 1:]

    # Only the first close needs a bootstrap pane. Never adopt a session
    # just because its name matches. The helper lock serializes all clients.
    hold = next((s for s, info in sessions.items() if info[3] == SHARED), None)
    placeholder = None
    if hold:
        token, attached, grouped, _ = sessions[hold]
        if not token or attached != '0' or grouped != '0':
            raise ValueError('undo session reopened; retry after recovery')
    else:
        token = secrets.token_hex(12)
        hold, placeholder = tm('new-session', '-dP', '-F', '#{session_id} #{pane_id}',
                               '-s', HOLDER, '-c', '/', 'exec sleep 15').split()
    e.update(hold=hold, hold_token=token)
    try:
        if placeholder:
            tm('set', '-t', hold, HOLD_MARK, SHARED, ';', 'set', '-t', hold, MARK, token)
        if e['kind'] == 'pane':
            e['parked'] = tm('break-pane', '-dP', '-F', '#{window_id}',
                             '-s', target, '-t', hold + ':')
        else:
            tm('move-window', '-d', '-s', f'{sid}:{wid}', '-t', hold + ':')
            e['parked'] = wid
    finally:
        if placeholder:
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
        park(tm, e, windows, panes, sessions)
    e['contents'] = [p for p in tm.contents(e['hold'])
                     if scope == 'session' or p.startswith(e['parked'] + ':')]
    # Never start an expiration timer for unrelated or newly added work.
    expected = [p.split(':')[1:] for p in affected if scope != 'pane' or p.split(':')[1] == target]
    if sorted(expected) != sorted(p.split(':')[1:] for p in e['contents']):
        raise ValueError(f"workspace changed; kept live at {e['hold']}")
    now = time.monotonic()
    for previous in stack:
        if previous['owner'] == pid:
            previous['quick'] = 0
    e.update(deadline=now + grace, quick=now + min(quick, grace) if quick else 0)
    stack.append(e)
    save(tm, stack)
    if scope == 'session':
        tm('set', '-t', e['hold'], MARK, e['token'])
    start_clock(tm)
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
        tm.message(client, 'Commit window expired; prefix + u can still undo before expiry')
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
    sweep(tm, stack, [e])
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
            try:
                delay = tick(tm, args[0])
            except (RuntimeError, subprocess.TimeoutExpired):
                # A window can exit between validation and the guarded tmux
                # command. Re-read the stack; don't strand its siblings.
                if tm.option(CLOCK) != args[0]:
                    return
                delay = 1
            if not delay:
                return
            fcntl.flock(lock, fcntl.LOCK_UN)
            time.sleep(delay)
        if action in ('expire', 'tick-loop'):
            return  # Pre-migration timers have no authority over new work.
        if action == 'reconcile':
            stack = load(tm)
            sweep(tm, stack, [])
            if stack:
                start_clock(tm)
            else:
                tm('set', '-gu', CLOCK)
            # Migration only: an attached client may still be in the old table.
            for client, (_, table, *_) in tm.clients().items():
                if table == 'close-quick':
                    tm('switch-client', '-c', client, '-T', 'root')
            save(tm, stack)
            status(tm, stack)
            return
        client = args[2] if action == 'close' else args[0]
        try:
            stack = load(tm)
            if action == 'close':
                close(tm, stack, client, *args[:2])
            elif action == 'quit':
                heads = args[1][1:]
                if args[2] == '1':
                    resolve(tm, stack, 'commit', client, heads, quick=True)
                else:
                    tm('switch-client', '-c', client, '-T', 'close-quit', ';',
                       'refresh-client', '-t', client, ';',
                       'display-message', '-c', client, 'quit: q pane · w window · s session · Esc cancel')
            elif action == 'undo':
                heads = args[1][1:] if args[1].startswith('_') else None
                resolve(tm, stack, 'undo', client, heads)
            else:
                raise ValueError('Reload tmux.conf for the new keymap')
        except (RuntimeError, KeyError, ValueError, subprocess.TimeoutExpired) as exc:
            tm.message(client, f'close: {exc}')
            sweep(tm, load(tm), [])


if __name__ == '__main__':
    main(*sys.argv[1:])
