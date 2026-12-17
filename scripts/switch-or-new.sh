#!/usr/bin/env bash
# The picker behind prefix+C-Space: every pane in every session with a live
# preview, plus a deep search over pane contents. Runs inside a display-popup;
# args: socket and the client that opened it. New sessions start in the best
# z match for the typed name, or $HOME if there isn't one.
#
#   Enter     jump to the highlighted pane; if nothing matches, create a session
#             named exactly as typed and switch to it
#   C-Space   create a session named exactly as typed even when things
#             fuzzy-match; refused if a session with that exact name exists
#   C-r       deep search: grep the typed text (literal; case-insensitive unless
#             it has a capital) in every pane's visible screen, whole scrollback
#             and the screen behind an alt-screen app. The list becomes the hits
#             with context previews; Enter jumps and copy-mode's own search puts the
#             first occurrence in frame (n / N for the rest). C-r again re-searches; with an
#             empty query (or Backspace on an empty query) it goes back.
#   Esc       cancel
#
# tmux 3.8's switch-mode cannot do any of this: its keys are hardcoded, the
# typed filter is private and Enter is a no-op when nothing matches. A popup
# gets keys before any key table, so C-Space is free here.
#
# Sub-commands used by the fzf bindings (invoked through this file's shebang):
#   panes <socket>                        print the pane list
#   search <tmp> <socket>                 print hits for the query in <tmp>/query
#   context <tmp> <pane> <line> <kind>    preview a hit in context
#   mode <tmp> <socket> <query>           C-r: toggle, prints fzf actions
#   backspace <tmp> <query>               Backspace on an empty query: go back
TAB=$'\t'
NL=$'\n'
me=$0
H_PANES='Enter: jump to pane / new session if no match   C-Space: new session as typed   C-r: deep-search pane contents for the query   Esc: cancel'
H_SEARCH='Enter: jump - copy-mode lands on the first hit, n / N step through the rest   C-r: search again / back when the query is empty   Backspace on empty: back   Esc: cancel'

# Deep search: one streaming pipeline per pane, all started at once. Each
# pane's capture flows straight through grep (line-buffered) into the result
# formatter, so hits appear in the picker the moment they are found while the
# big panes are still streaming. The tee keeps a copy for the context preview.
#   screen captured without -a: the live screen (normal, or the alternate
#   screen while an app has one up) with its scrollback; with -a: the saved
#   normal screen behind such an app.
hitfmt() {
    # stdin: grep -n output. Lines: pane, line, kind, -, where, label, hit.
    #   line 1 = oldest scrollback line; lines > history_size are on screen.
    awk -v pid="$1" -v kind="$2" -v hsize="$4" -F '\t' '
        {
            if (++count > 50000) exit
            n = $0; sub(/:.*/, "", n); sub(/^[0-9]+:/, "")
            where = (kind == "alt") ? "saved" : ((n + 0 > hsize + 0) ? "visible" : "history")
            hay = $0; needle = ENVIRON["Q"]; if (ENVIRON["CI"] == 1) { hay = tolower(hay); needle = tolower(needle) }
            i = index(hay, needle); st = (i > 41) ? i - 40 : 1
            win = substr($0, st, 160); if (st > 1) win = "…" win; if (st + 160 <= length($0)) win = win "…"
            gsub(/\t/, " ", win)
            if (!touched) { printf "" > ENVIRON["FOUND"]; close(ENVIRON["FOUND"]); touched = 1 }
            printf "%s\t%s\t%s\t-\t%s\t%s\tL%s: %s\n", pid, n, kind, where, ENVIRON["LABEL"], n, win
            fflush()
        }'
}
search_worker() {
    tmp=$1 socket=$2 pid=$3 height=$4 hsize=$5 label=$6; shift 6
    mux() { tmux -S "$socket" "$@"; }
    export LABEL=$label FOUND=$tmp/found
    printf '%s\n' "$label" > "$tmp/$pid.label"
    {
        mux capture-pane -p -a -q -t "$pid" > "$tmp/$pid.alt" 2>/dev/null
        [ -s "$tmp/$pid.alt" ] && grep "$@" "$tmp/$pid.alt" | hitfmt "$pid" alt 0 0
        mux capture-pane -p -S - -E - -t "$pid" | tee "$tmp/$pid.normal" | grep "$@" | hitfmt "$pid" normal "$height" "$hsize"
    } 2>/dev/null
}

case $1 in
panes)
    # session id, window id, pane id, two spare fields (so hits and panes share
    # --with-nth=6..), then what fzf shows and searches.
    tmux -S "$2" list-panes -a -f '#{==:#{@tmux_close_pending},}' -F "#{session_id}$TAB#{window_id}$TAB#{pane_id}$TAB$TAB$TAB#{session_name}:#{window_index}.#{pane_index} #{window_name} · #{pane_current_command} · #{pane_current_path}#{?pane_active,#{?window_active,#{?session_active, (current),},},}"
    exit 0 ;;
context)
    tmp=$2 pid=$3 n=$4 kind=$5
    [ "$kind" != none ] || { echo 'No pane contains it.'; exit 0; }
    printf '\033[1m%s\033[0m  (%s)\n' "$(cat "$tmp/$pid.label" 2>/dev/null)" "$kind"
    f=$tmp/$pid.$kind
    [ -s "$f" ] || exit 0
    awk -v s=$((n - 8)) -v e=$((n + 8)) -v n="$n" 'NR >= s && NR <= e { if (NR == n) printf "\033[7m%s\033[0m\n", $0; else print }' "$f"
    exit 0 ;;
search)
    tmp=$2 socket=$3
    mux() { tmux -S "$socket" "$@"; }
    phrase=$(cat "$tmp/query")
    # Literal match; ignore case unless the phrase has a capital letter.
    ci=1
    case $phrase in *[[:upper:]]*) ci=0 ;; esac
    export CI=$ci Q=$phrase
    set -- -n -F
    [ "$ci" = 1 ] && set -- "$@" -i
    set -- "$@" --line-buffered -- "$phrase"
    rm -f "$tmp"/*.normal "$tmp"/*.alt "$tmp"/*.label "$tmp/found"
    while IFS=$TAB read -r pid height hsize label; do
        [ -n "$pid" ] || continue
        search_worker "$tmp" "$socket" "$pid" "$height" "$hsize" "$label" "$@" &
    done <<EOF
$(mux list-panes -a -f '#{==:#{@tmux_close_pending},}' -F "#{pane_id}$TAB#{pane_height}$TAB#{history_size}$TAB#{session_name}:#{window_index}.#{pane_index} #{window_name}")
EOF
    wait
    # Only known once every pane has finished streaming.
    [ -e "$tmp/found" ] || printf -- '-\t-\tnone\t-\t-\t-\tNo pane contains it - C-r to search again / Backspace to go back\n'
    exit 0 ;;
mode)
    # C-r. The query goes through a file: it must never be spliced into a
    # command string.
    tmp=$2 socket=$3 query=$4
    back() {
        rm -f "$tmp/mode"
        printf "change-prompt(Switch > )+change-header(%s)+change-preview(tmux -S '%s' capture-pane -p -e -t {3})+reload('%s' panes '%s')\n" \
            "$H_PANES" "$socket" "$me" "$socket"
    }
    if [ "$(cat "$tmp/mode" 2>/dev/null)" = search ]; then
        if [ -z "$query" ]; then back; else
            printf '%s' "$query" > "$tmp/query"
            printf "reload('%s' search '%s' '%s')\n" "$me" "$tmp" "$socket"
        fi
    elif [ -z "$query" ]; then
        printf 'change-header(Type something first - %s)\n' "$H_PANES"
    else
        echo search > "$tmp/mode"
        printf '%s' "$query" > "$tmp/query"
        printf "change-prompt(Contents > )+change-header(%s)+change-preview('%s' context '%s' {1} {2} {3})+reload('%s' search '%s' '%s')\n" \
            "$H_SEARCH" "$me" "$tmp" "$me" "$tmp" "$socket"
    fi
    exit 0 ;;
backspace)
    tmp=$2 query=$3
    if [ -z "$query" ] && [ "$(cat "$tmp/mode" 2>/dev/null)" = search ]; then
        rm -f "$tmp/mode"
        socket=$(cat "$tmp/socket")
        printf "change-prompt(Switch > )+change-header(%s)+change-preview(tmux -S '%s' capture-pane -p -e -t {3})+reload('%s' panes '%s')\n" \
            "$H_PANES" "$socket" "$me" "$socket"
    else
        echo backward-delete-char
    fi
    exit 0 ;;
esac

socket=$1 client=$2
mux() { tmux -S "$socket" "$@"; }
notice() { mux display-message -c "$client" "$1"; }
escape_format() { printf '%s' "$1" | sed 's/#/##/g'; }

if ! command -v fzf >/dev/null 2>&1; then
    notice 'Switch: fzf is required'
    exit 1
fi

tmp=$(mktemp -d "${TMPDIR:-/tmp}/tmux-switch.XXXXXX") || exit 1
trap 'rm -rf "$tmp"' EXIT
printf '%s\n' "$socket" > "$tmp/socket"

# --print-query: line 1 is always the typed text; line 2 is the chosen entry
# and is only present when Enter landed on one.
# --layout=default anchors the list to the bottom like choose-tree: the best
# match, the instructions and the prompt sit together (reverse-list leaves the
# list at the top with a gap above the prompt).
choice=$("$me" panes "$socket" |
    FZF_DEFAULT_OPTS='' FZF_DEFAULT_OPTS_FILE='' fzf --sync --height=100% --layout=default --info=inline --cycle \
        --print-query --delimiter="$TAB" --with-nth=6.. \
        --prompt='Switch > ' --header="$H_PANES" \
        --preview="tmux -S '$socket' capture-pane -p -e -t {3}" \
        --preview-window='right,55%,border-left' \
        --bind='enter:accept-or-print-query' \
        --bind='ctrl-space:print-query' \
        --bind="ctrl-r:transform:'$me' mode '$tmp' '$socket' {q}" \
        --bind="backspace:transform:'$me' backspace '$tmp' {q}"
) || exit 0

query=${choice%%"$NL"*}
match=${choice#*"$NL"}
[ "$match" = "$choice" ] && match=

if [ "$(cat "$tmp/mode" 2>/dev/null)" = search ]; then
    # Deep-search mode: only a hit can be chosen; a bare query means nothing.
    [ -n "$match" ] || exit 0
    IFS=$TAB read -r pid n kind used where _ <<< "$match"
    [ "$kind" != none ] || exit 0
    mux switch-client -c "$client" -Z -t "$pid" || { notice 'Switch: that pane is gone'; exit 1; }
    if [ "$kind" = normal ]; then
        # Land through copy-mode's own search: the first occurrence is put in
        # frame and n / N step through the rest. (Not goto-line: its numbering
        # shifts with trailing blank lines or a prompt line at the bottom.)
        phrase=$(cat "$tmp/query")
        mux copy-mode -t "$pid"
        [ "$where" = history ] && mux send-keys -t "$pid" -X history-top
        if [[ $phrase == *[[:upper:]]* ]]; then
            # The deep search was case-sensitive: so is the copy-mode one.
            mux send-keys -t "$pid" -X search-forward-text -- "$phrase"
        else
            # Case-insensitive deep search: the same, as an extended regex.
            re=; i=0
            while [ $i -lt ${#phrase} ]; do
                ch=${phrase:$i:1}
                case $ch in
                    [a-z]) re+="[$ch${ch^^}]" ;;
                    '.'|'['|']'|'\'|'*'|'+'|'?'|'('|')'|'{'|'}'|'|'|'^'|'$') re+="\\$ch" ;;
                    *) re+=$ch ;;
                esac
                i=$((i+1))
            done
            mux send-keys -t "$pid" -X search-forward -- "$re"
        fi
    fi
    exit 0
fi

if [[ $match == *"$TAB"* ]]; then
    # A listed pane: -t takes the pane, so the session, window and active pane
    # all follow, and -Z keeps a zoomed window zoomed on the new pane.
    IFS=$TAB read -r sid wid pid _ <<< "$match"
    mux switch-client -c "$client" -Z -t "$pid" || notice 'Switch: that pane is gone'
    exit 0
fi

# Otherwise only the typed text came back: make a session with that exact name.
name=$query
[ -n "$name" ] || exit 0
if mux has-session -t "=$name" 2>/dev/null; then
    notice "Switch: session '$(escape_format "$name")' already exists (Enter jumps to it)"
    exit 0
fi
# Resolve before creation so the first pane and the lazygit split hook both
# see the right start path. The rupa/z shim doesn't support `--` and treats
# -l as list mode, so never pass option-like names as queries.
cwd=$HOME
if [[ $name != -* ]] && resolved=$(zoxide query "$name" 2>/dev/null) &&
        [[ $resolved == /* && $resolved != *"$NL"* && -d $resolved ]]; then
    cwd=$resolved
fi
# The split hook runs before tmux resizes a detached session from default-size.
width=$(mux display-message -p -c "$client" '#{client_width}') || exit 1
# On failure tmux's error text is the only output ("duplicate session: x").
if ! sid=$(mux new-session -dP -x "$width" -F '#{session_id}' -s "$(escape_format "$name")" \
        -c "$(escape_format "$cwd")" 2>&1); then
    notice "Switch: $(escape_format "$sid")"
    exit 1
fi
mux switch-client -c "$client" -t "$sid"
