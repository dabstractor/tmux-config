#!/bin/sh
# copy-mode "a" (tmux.conf: send-keys -X pipe '<this> #{q:socket_path}').
# stdin = the current selection. The FIRST copy of a copy-mode instance
# REPLACES the clipboard; every later copy APPENDS to it.
#
# Why a script: tmux 3.8 (measured in /tmp/nvimlab):
#  * an if-shell branch run from a copy-mode key executes only ONE command;
#  * append-selection appends only once per buffer and takes no -b;
#  * pane-mode-changed does not fire on enter/exit (the conf uses -entered);
#  * `{ wl-paste; cat; } | wl-copy` races: the new wl-copy owns the clipboard
#    before wl-paste has read the old one.
# So tmux's own named paste buffer "clipappend" is the accumulator (reliable,
# no Wayland race), deleted on copy-mode entry, and the clipboard is set from
# it after every copy. Must stay silent and exit 0: a run-shell/pipe job that
# prints or fails flips the pane into view-mode on 3.8.
sock=$1; copy=${2:-wl-copy}; T="tmux -S $sock"; B=clipappend
{ $T show-buffer -b $B 2>/dev/null; cat; } | $T load-buffer -b $B - 2>/dev/null
$T show-buffer -b $B 2>/dev/null | $copy
exit 0
