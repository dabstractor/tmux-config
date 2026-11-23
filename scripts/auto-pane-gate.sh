#!/bin/sh
# auto-pane-gate.sh — dynamic gate for tmux-auto-pane's right-pane widening.
#
# Sets the global @auto-pane-right-threshold from the REAL display geometry:
#   280  (active)    when any attached client renders at ~fullscreen 4K
#                    (>= 3800 x 2000 px — 3840x2160 @ scale 1, no chrome)
#   9999 (inactive)  otherwise: windowed, other resolutions/scales, ssh,
#                    consoles (ptys with no pixel info report 0 — fail safe)
#
# Pixel geometry comes from the kernel winsize (TIOCGWINSZ ws_xpixel/ws_ypixel)
# of each client's tty — exactly what the terminal emulator publishes for its
# window — so it self-adapts to font size, monitor, scale, and fullscreen
# changes with no compositor tools and no hardcoded column counts.
#
# Font size is deliberately NOT gated here: the remaining cols>280 comparison
# still selects sizes 15-18 (a 19pt font on 4K yields 273 cols -> no widen).
#
# Wired from tmux.conf: once at config load, plus client-attached and
# client-resized hooks (a font-size or window-state change resizes the
# client, which re-fires this probe). Idempotent: sets an absolute value,
# so duplicate hook entries are harmless.

set -u

MIN_PX_W=3800
MIN_PX_H=2000
ON=280
OFF=9999

ttys=$(tmux list-clients -F '#{client_tty}' 2>/dev/null | tr '\n' ' ')

if [ -n "${ttys// /}" ] && [ "$(python3 - "$MIN_PX_W" "$MIN_PX_H" $ttys <<'PYEOF'
import sys, fcntl, termios, struct
minw, minh = int(sys.argv[1]), int(sys.argv[2])
hit = 0
for tty in sys.argv[3:]:
    try:
        with open(tty, 'rb') as f:
            _rows, _cols, w, h = struct.unpack(
                'HHHH', fcntl.ioctl(f, termios.TIOCGWINSZ, b'\0' * 8))
        if w >= minw and h >= minh:
            hit = 1
    except OSError:
        pass
print(hit)
PYEOF
)" = "1" ]; then
    tmux set-option -g @auto-pane-right-threshold "$ON"
else
    tmux set-option -g @auto-pane-right-threshold "$OFF"
fi
