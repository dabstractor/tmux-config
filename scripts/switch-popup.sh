#!/usr/bin/env bash
# scripts/switch-popup.sh -- the ONE Switch popup launcher.
#
# Both entry points call it:
#   - prefix+C-Space (outside Neovim), from tmux.conf
#   - the Neovim fast-triple root dispatch inside tmux.conf's root C-Space
#     binding (inside an if-shell branch, so it uses a direct script path --
#     command aliases are not expanded inside nested if-shell branches)
#
# Sizing is a parameter so each entry point keeps its historical footprint
# (75%x30% vs 90%x75%); everything else -- centering (-x C -y C), -E
# auto-close on exit, the explicit socket and client captured in the key
# binding's context, and the explicit Bash invocation of the picker -- lives
# here. switch-or-new.sh REQUIRES Bash (arrays, [[ ]], $'...', here strings),
# so it is invoked with bash, never sh.
#
# args: <socket_path> <client_name> <pane_id> [width] [height]
set -euo pipefail

socket=${1:?socket_path required}
client=${2:?client_name required}
pane=${3:?pane_id required}
width=${4:-75%}
height=${5:-30%}

exec tmux -S "$socket" display-popup \
    -c "$client" -t "$pane" -E -w "$width" -h "$height" -x C -y C -T " Switch " \
    bash "$HOME/.config/tmux/scripts/switch-or-new.sh" "$socket" "$client"