# shellcheck shell=bash
# Lives in the tmux config repo. tmux-restore's save hook loads adapters from
# ~/.config/tmux-restore/agents/, so that path is a symlink to this directory:
#   ln -s ../tmux/tmux-restore/agents ~/.config/tmux-restore/agents
# (the link is outside the repo: recreate it on a new machine). The file name is the
# adapter name (functions pi_bolt_*), so keep both as pi_bolt.sh.
# pi-bolt: a build of pi (https://github.com/badlogic/pi-mono) that runs as its own binary.
# Same session store (~/.pi/agent/sessions) and --session flag as pi, but comm/argv[0] are
# "pi-bolt", so the built-in pi.sh (node/bun-only) never matches and the pane would come back
# typed on the prompt. pi records no process->session mapping, so, in order:
#   1. alone in its directory: the file written most recently since the process started (pi.sh's rule)
#   2. shared directory: a file *created* (name timestamp) within 3 s of the process start,
#      only when no sibling started in that window. `pi-bolt -r` resumes an older file, so it
#      stays typed rather than guessed.
# Fork-light on purpose: this runs for every pi-bolt pane on every save, and a fork or spawn
# costs ~8 ms here. The obvious lib.sh building blocks are not obvious costs: proc_open_files
# is a readlink per descriptor, alone_in_cwd a readlink per sibling, proc_start_epoch ~30 ms
# (it runs date), file_mtime a stat per file (some session dirs hold 400+). The first version
# cost ~4 s per save. This one makes exactly two spawns per pane: readlink (all cwds), stat or
# date; everything else is read from /proc with builtins.

pi_bolt_match() {
	[[ $(proc_comm "$1") == pi-bolt || $(proc_name "$1") == pi-bolt ]]
}

# Sets PI_START to the second at which $1 started: field 22 of /proc/PID/stat (clock ticks
# since boot; CLK_TCK is 100 on Linux) plus /proc/stat's btime. No fork, no spawn.
pi_bolt_start() {
	local line fields k v
	PI_START=
	{ read -r line; } < "/proc/$1/stat" 2>/dev/null || return 1
	read -ra fields <<< "${line##*) }"   # after "pid (comm) " the fields start at 3 (state)
	while read -r k v _; do
		[[ $k == btime ]] && { PI_START=$((v + ${fields[19]} / 100)); return 0; }
	done < /proc/stat
	return 1
}

pi_bolt_session() {
	local pid=$1 dir="" cwd="" since="" enc f q i line e newest="" newest_m=0 key lo hi found=0 shared=0
	local sibs=() cwds=() targets=() starts=() win=() mtime name
	local -a argv=()
	# 0. exact: a pane that was itself restored runs `pi-bolt --session <file>` (or an id). That
	#    is the conversation -- no heuristic -- and it keeps restore -> save -> restore stable.
	mapfile -d '' -t argv < "/proc/$pid/cmdline" 2>/dev/null
	for i in "${!argv[@]}"; do
		[[ ${argv[i]} == --session && -n ${argv[i+1]:-} ]] || continue
		if [[ -f ${argv[i+1]} ]]; then printf '%s\n' "${argv[i+1]}"; return 0; fi
		local -a hit=()
		hit=("$HOME/.pi/agent/sessions/"*/*"${argv[i+1]}"*.jsonl)
		if ((${#hit[@]} == 1)); then printf '%s\n' "${hit[0]}"; return 0; fi
	done
	pi_bolt_start "$pid" && since=$PI_START || return 1
	while IFS= read -r -d '' e; do
		[[ $e == PI_CODING_AGENT_DIR=* ]] && { dir=${e#PI_CODING_AGENT_DIR=}; break; }
	done < "/proc/$pid/environ" 2>/dev/null
	dir=${dir:-$HOME/.pi/agent}
	# Every pi-bolt on the box (one pgrep: a bash loop over /proc costs more), then all their
	# cwds in one readlink.
	mapfile -t sibs < <(pgrep -x pi-bolt)
	for q in "${sibs[@]}"; do cwds+=("/proc/$q/cwd"); done
	mapfile -t targets < <(readlink "${cwds[@]}" 2>/dev/null)
	for i in "${!sibs[@]}"; do [[ ${sibs[i]} == "$pid" ]] && cwd=${targets[i]}; done
	[[ -n $cwd ]] || cwd=$(proc_cwd "$pid")
	enc=${cwd#/}
	enc=${enc//[\/\\:]/-}
	dir=${dir/#\~/$HOME}/sessions/--$enc--
	for i in "${!sibs[@]}"; do
		[[ ${sibs[i]} != "$pid" && ${targets[i]-} == "$cwd" ]] || continue
		pi_bolt_start "${sibs[i]}" && starts+=("$PI_START")
		((++shared))
	done
	if ((shared == 0)); then
		# 1. alone: the whole directory's mtimes in one stat.
		while read -r mtime name; do
			[[ $mtime =~ ^[0-9]+$ ]] || continue
			((mtime >= since && mtime > newest_m)) && { newest=$name; newest_m=$mtime; }
		done < <(stat -c '%Y %n' "$dir"/*.jsonl 2>/dev/null)
		[[ -n $newest ]] && { printf '%s\n' "$newest"; return 0; }
		return 1
	fi
	for e in "${starts[@]}"; do
		((e - since <= 3 && since - e <= 3)) && return 1
	done
	# 2. the creation window as YYYYMMDDHHMMSS. One date call per bound: GNU date (coreutils
	# 9.12) honours only the last -d, so a single call left hi empty and this rule never matched.
	lo=$(date -u -d "@$((since - 1))" +%Y%m%d%H%M%S)
	hi=$(date -u -d "@$((since + 3))" +%Y%m%d%H%M%S)
	for f in "$dir"/*.jsonl; do
		[[ -f $f ]] || continue
		f=${f##*/}
		key=${f//[^0-9]/}
		if (( ${key:0:14} >= lo && ${key:0:14} <= hi )); then newest=$dir/$f; ((++found)); fi
	done
	((found == 1)) && { printf '%s\n' "$newest"; return 0; }
	return 1
}

pi_bolt_resume() { printf 'pi-bolt --session %q' "$2"; }

# No pi_bolt_continue on purpose: without it the hook takes its "can't reopen -> plain
# command" path instead of falling back to `pi-bolt -c`, which must never be saved.
