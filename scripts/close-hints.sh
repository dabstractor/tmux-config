#!/bin/sh
# tmux calls every non-default key table a prefix. Keep Tubular's theme and
# genuine prefix feedback without painting the quick undo hint as a prefix.
socket=$1
mux() { tmux -N -S "$socket" "$@"; }
for opt in @tubular_mode_bg @tubular_mode_fg @tubular_pill_bg @tubular_pill_fg \
           @tubular_icon_fg @_tubular_pane_border_format_rendered status-left \
           pane-active-border-style pane-border-style pane-border-format \
           window-status-activity-style window-status-bell-style window-status-format; do
    value=$(mux show-options -gqv "$opt") || continue
    case $value in
        *'#{?client_prefix,'*)
            value=$(printf '%s' "$value" | sed 's/#{?client_prefix,/#{?#{?#{==:#{client_key_table},close-quick},0,#{client_prefix}},/g')
            mux set-option -g "$opt" "$value" || exit 1 ;;
    esac
done
exit 0
