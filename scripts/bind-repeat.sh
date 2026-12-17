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

# Tubular follows the actual table until exit, including repeat-time expiry.
exec tmux -S "$socket" \
    bind-key -r -T "$table" -- "$key" "$command" \; \
    bind-key -T prefix -- "$key" "switch-client -T $table; send-keys -K; run-shell -C '#{@tubular_refresh}'"
