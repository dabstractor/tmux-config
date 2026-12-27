#!/bin/sh
# tmux-pane-marks binds its mark and jump keys without a repaint. Tubular colors
# its two key tables (@tubular_marks_*, tubular.conf), so every exit from them has
# to repaint the pane borders: tmux repaints them on a table switch, but not when
# a table resets after a key. After each plugin load, re-bind every key the plugin
# just bound with refresh-client appended. list-keys prints valid tmux
# configuration, so its lines are re-sourced as they are. Keys that are not the
# plugin's (Any, bound by tmux.conf) or already carry the refresh are left alone.
# No tables yet (plugin not installed): nothing to do.
#
# Usage, right after the TPM load in tmux.conf:
#   run-shell '~/.config/tmux/scripts/pane-marks-repaint.sh #{q:socket_path}'
socket=${1:-}
[ -n "$socket" ] || exit 0
for table in tmux_pane_marks_marks_table tmux_pane_marks_jumps_table; do
	tmux -S "$socket" list-keys -T "$table" 2>/dev/null |
		awk '$4 != "Any"' |
		grep -v 'refresh-client' |
		sed 's/$/ \\; refresh-client/' |
		tmux -S "$socket" source-file - 2>/dev/null
done
exit 0
