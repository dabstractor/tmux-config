#!/bin/sh
# Window switcher with "new session from typed text". Runs inside a
# display-popup (see the prefix+C-Space binding in tmux.conf); args are the
# socket, the client that opened the popup, and that client's active pane.
#
# Replaces tmux 3.8's `switch-mode`, which cannot do this: its keys are
# hardcoded (no key table), the typed filter is private, and Enter is a no-op
# when nothing matches.
#
#   Enter     jump to the highlighted window (in any session); if nothing
#             matches, create a session named exactly as typed and switch to it
#   C-Space   create a session named exactly as typed even when things
#             fuzzy-match; refused if a session with that exact name exists
#   Esc       cancel
socket=$1 client=$2 pane=$3

mux() { tmux -S "$socket" "$@"; }
notice() { mux display-message -c "$client" "$1"; }
escape_format() { printf '%s' "$1" | sed 's/#/##/g'; }

if ! command -v fzf >/dev/null 2>&1; then
    notice 'Switch: fzf is required'
    exit 1
fi

# Every window in every session as "$session:@window<TAB>text". fzf only sees
# the text (cut -f2-); the id column resolves a chosen line to exact ids so
# tmux's target abbreviations can never pick a different session.
TAB=$(printf '\t')
full=$(mux list-windows -a -F "#{session_id}:#{window_id}$TAB#{session_name}:#{window_index} #{window_name}#{?session_active,#{?window_active, (current),},}") || exit 0
[ -n "$full" ] || exit 0

# --print-query: line 1 is always the typed text; line 2 is the chosen window
# and is only present when Enter landed on a match.
choice=$(printf '%s\n' "$full" | cut -f2- |
    FZF_DEFAULT_OPTS='' FZF_DEFAULT_OPTS_FILE='' fzf --sync --height=100% --layout=reverse \
        --print-query --prompt='Switch > ' \
        --header='Enter: jump / new session if no match   C-Space: new session named as typed   Esc: cancel' \
        --bind='enter:accept-or-print-query' \
        --bind='ctrl-space:print-query'
) || exit 0

NL='
'
query=${choice%%"$NL"*}
match=${choice#*"$NL"}
[ "$match" = "$choice" ] && match=

if [ -n "$match" ]; then
    # A listed window: switch the client to that session and window.
    ids=$(M="$match" awk -F"$TAB" 'substr($0, index($0, "\t") + 1) == ENVIRON["M"] { print $1; exit }' <<EOF
$full
EOF
)
    if [ -z "$ids" ]; then
        notice 'Switch: that window is gone'
    else
        mux switch-client -c "$client" -t "${ids%%:*}:${ids#*:}." ||
            notice 'Switch: that window is gone'
    fi
    exit 0
fi

# Otherwise only the typed text came back: make a session with that exact name.
name=$query
[ -n "$name" ] || exit 0
if mux has-session -t "=$name" 2>/dev/null; then
    notice "Switch: session '$(escape_format "$name")' already exists (Enter jumps to it)"
    exit 0
fi
cwd=$(mux display-message -p -t "$pane" '#{pane_current_path}' 2>/dev/null)
# On failure tmux's error text is the only output ("duplicate session: x").
if ! sid=$(mux new-session -dP -F '#{session_id}' -s "$(escape_format "$name")" \
        ${cwd:+-c "$(escape_format "$cwd")"} 2>&1); then
    notice "Switch: $(escape_format "$sid")"
    exit 1
fi
mux switch-client -c "$client" -t "$sid"
