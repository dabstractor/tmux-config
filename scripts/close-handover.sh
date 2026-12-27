#!/bin/sh
# tmux-soft-close handover, for tmux.conf. Runs synchronously against the server
# that is sourcing the config:
#
#   close-handover.sh SOCKET before   before TPM initializes the plugin
#   close-handover.sh SOCKET verify   right after
#
# This config used to carry its own soft-close helper (scripts/soft-close.py),
# and its bindings, hook, clock and ledger live on in a server until that server
# hands over. The two never manage the same work:
#
# before  Work still pending under the old helper keeps the old helper for this
#         load: the plugin's key options are blanked, so it binds nothing, and
#         the old bindings, hook and options stay untouched. One short message
#         says why. Undo it or wait, then reload.
# verify  TPM says nothing when a plugin is missing and discards its stderr.
#         Unless the plugin took every key this config gives it, nothing is
#         retired: the keys still run whatever ran before, the old helper where
#         it was installed, and it keeps its hook and options. One message says
#         that the plugin is not loaded. A close never falls back to a native
#         kill. Once the plugin owns the keys, the old hook slot and options go,
#         matched by exact content; nothing else is read, moved or destroyed.
set -u

socket=${1:-}
mode=${2:-}
case $socket in /*) ;; *) exit 1 ;; esac
case $mode in before|verify) ;; *) exit 1 ;; esac

# The old helper's objects. A stale clock or head value alone is residue, not
# work: only a non-empty ledger or a session it marked holds anything.
legacy_hook='client-session-changed[901] run-shell -C "set-option -u -t #{q:hook_session} @tmux_close_pending"'
legacy_options='@close_grace_pane @close_grace_window @close_grace_session @close_quick_window
    @close_heads @close_commit_clients @close_undo_clients @close_undo_window_clients
    @close_pending @close_stack @close_clock'
plugin_options='pane-key window-key session-key undo-key quick-key otherwise-table'

tmux_bin=$(command -v tmux) || exit 1
unset TMUX TMUX_PANE
mux() { "$tmux_bin" -N -S "$socket" "$@" 2>/dev/null; }
option() { mux show-options -gqv "$1"; }

pending() {
    case $(option @close_stack) in ''|'[]') ;; *)
        echo "a close from the old helper is pending"; return ;; esac
    held=$(mux list-sessions -F '#{session_id} #{@tmux_close_pending}#{@tmux_close_holding}' \
        | awk 'NF > 1 {printf "%s%s", sep, $1; sep = " "}')
    [ -n "$held" ] || return 0
    echo "old parked work is in session $held"
}

if [ "$mode" = before ]; then
    why=$(pending)
    [ -n "$why" ] || exit 0
    for name in $plugin_options; do
        mux set-option -g "@soft-close-$name" ''
    done
    mux display-message "tmux-soft-close: postponed: $why. Undo it (prefix u) or wait, then reload."
    exit 0
fi

# Postponed: 'before' already said why.
[ -z "$(pending)" ] || exit 0
missing=
for kind in pane window session undo quick; do
    for key in $(option "@soft-close-$kind-key"); do
        mux list-keys -T prefix -F '#{key_command}' "$key" | grep -q 'soft-close\.py' \
            || missing="$missing $key"
    done
done
if [ -n "$missing" ]; then
    mux display-message "tmux-soft-close: not loaded: prefix +$missing not bound. Nothing falls back to a kill."
    exit 0
fi
mux show-hooks -g client-session-changed | grep -Fxq -- "$legacy_hook" \
    && mux set-hook -gu 'client-session-changed[901]'
for name in $legacy_options; do
    mux set-option -gu "$name"
done
exit 0
