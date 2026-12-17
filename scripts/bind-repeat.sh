#!/bin/sh
# Called at config load. Keypresses use only native tmux commands.
set -eu
socket=$1 key=$2 table=$3 command=$4

case $table in
    ''|root|prefix|*[!a-zA-Z0-9_-]*)
        printf 'Invalid repeat table: %s\n' "$table" >&2
        exit 2
        ;;
esac

# tmux treats a trailing semicolon in a CLI argument as a command separator.
case $key in
    *';') key=${key%;}'\;' ;;
esac

# The status bar follows the table automatically; borders need a repaint.
# Repaint on entry and just after the 500 ms repeat timeout, without a shell.
exec tmux -S "$socket" \
    bind-key -r -T "$table" -- "$key" "$command; run-shell -bC -d 0.55 refresh-client" \; \
    bind-key -T prefix -- "$key" "switch-client -T $table; send-keys -K; refresh-client"
