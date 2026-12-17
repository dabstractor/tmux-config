#!/usr/bin/env bash
# post-save-all guard for tmux-resurrect.
#
# A save taken while the session is being torn down (shutdown, logout, crash) records panes with
# an EMPTY path: the shell is gone, so #{pane_current_path} is blank. tmux restores an empty path
# as "no -c", i.e. into whatever directory the tmux client ran in -- after a reboot, $HOME.
# tmux-resurrect re-points its `last` symlink on EVERY save, so one such save silently becomes
# the next reboot's restore: "a bunch of panes in ~ with nothing running" (2026-12-17 17:18).
#
# tmux-resurrect evals this hook after each save, once it has updated `last`. If `last` points at
# a degraded save, the file is set aside (.degraded) and `last` is pointed at the newest healthy
# save instead. Healthy = at least one pane line, and every pane line has a path and the
# hook's command field. If nothing healthy exists, `last` is removed: no restore beats a broken one.
#
#   set -g @resurrect-hook-post-save-all '~/.config/tmux/scripts/resurrect-save-guard.sh'
# $1 overrides the resurrect dir (testing); else @resurrect-dir, else tmux-resurrect's default.

set -u
dir=${1:-}
if [[ -z $dir ]]; then
	dir=$(tmux show -gqv @resurrect-dir 2>/dev/null)
	dir=${dir:-$HOME/.local/share/tmux/resurrect}
fi
dir=${dir%/}
last=$dir/last
[[ -L $last ]] || exit 0
cur=$dir/$(readlink "$last")
[[ -f $cur ]] || exit 0

healthy() {
	local f=$1 line panes=0
	local -a fields
	[[ -s $f ]] || return 1
	while IFS= read -r line; do
		case $line in pane$'\t'*)
			IFS=$'\t' read -r -a fields <<< "$line"
			((${#fields[@]} >= 11)) || return 1 # truncated or malformed line
			[[ ${fields[7]} == :?* ]] || return 1 # empty path
			panes=$((panes + 1))
			;;
		esac
	done < "$f"
	((panes > 0))
}

healthy "$cur" && exit 0
mv "$cur" "$cur.degraded" 2>/dev/null
newest_good=""
while IFS= read -r f; do
	healthy "$f" && { newest_good=$f; break; }
done < <(find "$dir" -maxdepth 1 -name 'tmux_resurrect_*.txt' -printf '%T@ %p\n' 2>/dev/null | sort -rn | cut -d' ' -f2-)
if [[ -n $newest_good ]]; then
	ln -sfn "$(basename "$newest_good")" "$last"
else
	rm -f "$last"
fi
exit 0
