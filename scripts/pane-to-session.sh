#!/bin/sh
# Run inside the popup, but address the client and pane that opened it.
socket=$1 client=$2 pane=$3
source_session=${pane%%:*}

mux() { tmux -S "$socket" "$@"; }
notice() { mux display-message -c "$client" "$1"; }
escape_format() { printf '%s' "$1" | sed 's/#/##/g'; }

if ! command -v fzf >/dev/null 2>&1; then
    notice 'Move pane: fzf is required'
    exit 1
fi

sessions=$(mux list-sessions -O name -F '#{session_id} #{session_name}') || exit 1
choice=$(
    while IFS= read -r row; do
        [ "${row%% *}" = "$source_session" ] || printf '%s\n' "${row#* }"
    done <<EOF | FZF_DEFAULT_OPTS='' FZF_DEFAULT_OPTS_FILE='' fzf --sync --layout=reverse \
        --prompt='Session name > ' \
        --header='Enter: pick match or create if none
Alt+N: use typed name | Esc: cancel' \
        --bind='enter:accept-or-print-query,alt-n:become(printf "%s\n" {q})'
$sessions
EOF
) || exit 0
[ -n "$choice" ] || exit 0

# Resolve exact names to IDs so tmux's target abbreviations never pick a session.
destination=
while IFS= read -r row; do
    if [ "${row#* }" = "$choice" ]; then
        destination=${row%% *}
        break
    fi
done <<EOF
$sessions
EOF
if [ "$destination" = "$source_session" ]; then
    notice 'Move pane: already in that session'
    exit 1
fi

if ! cwd=$(mux display-message -p -t "$pane" '#{pane_current_path}'); then
    notice 'Move pane: source pane is no longer available'
    exit 1
fi

placeholder=
set --
if [ -z "$destination" ]; then
    # new-session needs an initial window. Keep it idle until the real pane arrives.
    if ! created=$(mux new-session -dP -F '#{session_id} #{window_id}' \
        -s "$(escape_format "$choice")" -c "$(escape_format "$cwd")" 'read -r _'); then
        notice 'Move pane: could not create session'
        exit 1
    fi
    destination=${created%% *}
    placeholder=${created#* }
    set -- -n "$choice"
fi

if ! moved=$(mux break-pane -dP -F '#{window_id}' -s "$pane" -t "$destination:" "$@"); then
    [ -z "$placeholder" ] || mux kill-window -t "$destination:$placeholder"
    notice 'Move pane: could not move the source pane'
    exit 1
fi

# A moved pane is not a fresh shell; skip the automatic lazygit split.
mux set-option -w -t "$destination:$moved" @pane_breakout 1
[ -z "$placeholder" ] || mux kill-window -t "$destination:$placeholder"
mux switch-client -c "$client" -t "$destination:$moved."
