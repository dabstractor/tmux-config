#!/bin/sh
# stash-others.sh -- prefix+C-c, close-ladder rung 3 (tmux.conf, docs/keymap-standard.md §2):
# "close" every OTHER pane of the current window while keeping its process alive.
# Each one gets the prefix+c treatment: break-pane -d moves it into its own new
# window (not selected, placed right after the current window, auto-named after
# its command), so nothing is killed. The active pane stays where it is.
# Called from the key binding as:
#   stash-others.sh #{q:socket_path} #{q:window_id}
# Must stay silent and exit 0: a run-shell job that prints or fails flips the
# pane into view-mode on 3.8 (see scripts/clip-append.sh). Feedback goes through
# display-message, which is a harmless no-op when no client is attached.
[ $# -eq 2 ] || exit 0
sock=$1; win=$2
T="tmux -S $sock"

# Snapshot the pane ids first: breaking a pane out renumbers windows and pane
# indexes, but %N ids are stable. The active pane yields an empty line, which
# the word split in the for-loop drops.
others=$($T list-panes -t "$win" -F '#{?#{==:#{pane_active},1},,#{pane_id}}' 2>/dev/null)
[ -n "$others" ] || { $T display-message -d 1500 'stash: no other panes' >/dev/null 2>&1; exit 0; }

stashed=0; failed=0
for pane in $others; do
    if $T break-pane -d -s "$pane" >/dev/null 2>&1; then
        stashed=$((stashed + 1))
    else
        failed=$((failed + 1))
    fi
done
msg="stashed $stashed pane(s) as new windows"
[ "$failed" -eq 0 ] || msg="$msg; $failed failed"
$T display-message -d 1500 "stash: $msg" >/dev/null 2>&1
exit 0
