"""Disposable tmux server with a real terminal client. No TPM, hooks into the desktop or persistence."""
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import tempfile
import termios
import time

ROOT = Path(__file__).resolve().parents[1]


class Server:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='close-test-')
        self.home = Path(self.tmp.name)
        self.sock = str(self.home / 'socket')
        self.env = dict(PATH=os.environ['PATH'], HOME=str(self.home), TERM='xterm-256color',
                        LANG='C.UTF-8', SHELL='/bin/sh', XDG_CONFIG_HOME=str(self.home / '.config'))
        self.clients = []
        dest = self.home / '.config/tmux'
        dest.mkdir(parents=True)
        for name in ['plugins.conf', 'tmux.reset.conf', 'tubular.conf', 'repeat-keys.conf']:
            shutil.copy(ROOT / name, dest / name)
        (dest / 'scripts').mkdir()
        for name in ['soft-close.py', 'close-hints.sh', 'switch-popup.sh', 'switch-or-new.sh']:
            shutil.copy(ROOT / 'scripts' / name, dest / 'scripts' / name)
        # tmux.conf loads tmux-bind-repeat from where TPM installs it. Stage the plugin checkout
        # there (entry point + adapter only) so the isolated server runs the real artifact.
        plugin = dest / 'plugins' / 'tmux-bind-repeat'
        (plugin / 'scripts').mkdir(parents=True)
        for rel in ['bind_repeat.tmux', 'scripts/bind-repeat.sh']:
            shutil.copy(ROOT / 'plugins' / 'tmux-bind-repeat' / rel, plugin / rel)
        # Both picker entry points call tmux-spyglass, which has its own suite. Stand in for its
        # launcher with the local one it replaced, so switch-picker.py keeps the rollback covered.
        opener = dest / 'plugins' / 'tmux-spyglass' / 'scripts' / 'open.sh'
        opener.parent.mkdir(parents=True)
        opener.symlink_to(dest / 'scripts' / 'switch-popup.sh')
        self.config = str(dest / 'tmux.conf')
        text = (ROOT / 'tmux.conf').read_text()
        text = '\n'.join(line for line in text.splitlines()
                         if 'auto-pane-gate.sh' not in line and not line.startswith("run '~/.tmux/"))
        Path(self.config).write_text(text + '\nset -g default-shell /bin/sh\nset -g default-command cat\n')

    def tmux(self, *args):
        p = subprocess.run(['tmux', '-S', self.sock, *args], env=self.env, cwd=self.home,
                           capture_output=True, text=True, timeout=6)
        if p.returncode:
            raise RuntimeError(f'{args}: {p.stderr}')
        return p.stdout.rstrip('\n')

    def start(self):
        self.tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'main', 'cat')
        self.tmux('source-file', self.config)
        return self.attach('main')

    def attach(self, session):
        master, slave = pty.openpty()
        termios.tcsetwinsize(slave, (36, 120))
        try:
            p = subprocess.Popen(['tmux', '-N', '-S', self.sock, 'attach', '-t', session],
                                 env=self.env, cwd=self.home, stdin=slave, stdout=slave, stderr=slave)
        finally:
            os.close(slave)
        self.clients.append((p, master))
        self.read(master, .1)
        return master

    def read(self, fd, duration):
        end = time.monotonic() + duration
        data = bytearray()
        while (left := end - time.monotonic()) > 0 and select.select([fd], [], [], left)[0]:
            data.extend(os.read(fd, 65536))
        return bytes(data)

    def stop(self):
        for proc, fd in self.clients:
            os.close(fd)
            proc.wait(timeout=3)
        if Path(self.sock).is_socket():
            self.tmux('-N', 'kill-server')  # private test socket only
        self.tmp.cleanup()
