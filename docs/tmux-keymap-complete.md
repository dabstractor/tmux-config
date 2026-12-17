# Reversible tmux close — quick reference

After the prefix: `c` closes a pane (12s), `Ctrl+c` or `Ctrl+w` a window (15s), `Shift+c` a session (30s). The last pane promotes to a window and the last window to a session. **Processes keep running during the grace period.**

- `Prefix u` restores the latest pending item throughout its retention period. **Lowercase `Prefix q`** commits that same pending item during the first five seconds. No bare undo or commit keys. Set `@close_quick_window` to `0` to disable the short commit window without shortening retention.
- Otherwise, `Prefix q` opens the quit table: `q`, `w`, or `s` immediately destroys the current pane, window, or session. Escape cancels. `Prefix Space` displays pane numbers.
- Undo is per client. All pending panes/windows share one temporary `__tmux_close_hold__` session; it disappears with its last window. Visiting it cancels expiry and returns parked work as intact windows. Changed windows are also returned rather than destroyed. Reloading recovers untracked windows. Whole-session closes stay in place and reopening cancels them. No live undo survives a server restart.
- Last-active stack: `Prefix v` for pane, `Prefix Ctrl+v` for window, `Prefix Shift+v` for the last relevant session. Plain splits remain on `%` (side by side) and `s` (stacked).
- Reload with `Prefix Ctrl+r`. Regression check: `python3 -B tests/close-lifecycle.py` (private test sockets, no TPM or persistence plugins).

## Original implementation brief (historical)

The quick reference above supersedes the original timings, quick shortcuts, and last-active keys below.

You are the new implementing Pi session in `/home/dustin/.config/tmux`. Dustin is monitoring you. Implement the changes now, not just a plan or review. This brief supersedes `docs/tmux-keymap-plan.md`, especially its Phase 1 cutoff, its reservations for later, and any stale comments saying to disable or preserve the old close ladder. **The entire close lifecycle is in scope now. Removing a shortcut without a functioning replacement is a failed implementation.** Work through to an integrated, tested result yourself.

## Starting point

The working tree already contains valuable uncommitted Phase 1 work from another session. Read current files, capture a pre-edit baseline and review `git status`/diff; don't start from HEAD or undo anyone else's work. The files were changing recently: the old c family was disabled in one revision and restored on disk in a later one. Live keys may differ. Review `tmux.conf`, `tmux.reset.conf`, `plugins.conf`, `repeat-keys.conf`, `tubular.conf`, `scripts/switch-popup.sh`, `scripts/switch-or-new.sh`, and relevant helper/plugin interfaces. Do not edit installed plugins. Use targeted changes, a small cohesive helper if needed (Python stdlib is fine), and concise maintainable comments. Keep this project self-contained. Don't stage, commit, install, or change OS, QMK, terminal or Neovim config.

Live tmux is the user's workspace and includes you and other agents. **Read-only inspection of live bindings only. No live reload, live key injections, live closes, cleanup, clipboard changes, or restore/save.** Use a private disposable tmux socket and temporary HOME/XDG with isolated shells for every behavioral test. Clear inherited TMUX/TMUX_PANE on test startup, make nested commands use the test socket, and isolate external hooks, TPM installs, persistence, agents and other side effects. Never use a global shutdown command. Keep the user's real sessions, data, edits and running agents untouched. Leave activation to Dustin.

## Required behavior — one deliverable

All keys below follow tmux prefix unless explicitly called unprefixed. The prefix is a Control mod-tap, so **Ctrl is the first escalation**, not Shift. Existing Neovim-aware C-Space dispatch, repeat tables and browser-style window navigation must continue working.

| Key | New behavior |
| --- | --- |
| `c` | Soft-close current pane immediately, preserve live process for 15 seconds |
| `Ctrl+c` | Soft-close current window, 30 seconds |
| `Shift+c` (`C`) | Soft-close current session, 60 seconds |
| `Ctrl+w` | Same soft window close as Ctrl+c, no immediate kill |
| `u` | Undo most recent pending live close, restore and focus it |
| `Shift+q` (`Q`) | Commit most recent pending close immediately, never the focused replacement |
| `q q` | Immediately kill current pane, bypass retention |
| `q w` | Immediately kill current window, bypass retention |
| `q s` | Immediately kill current session, bypass retention |
| `q Escape` | Cancel quit table. Unknown input must not destroy anything |
| `Space` | Display pane numbers (replaces q's former job) |

No more `q Enter`. Do not bind `Ctrl+q` to a session kill: an extra beat holding Ctrl is easy. Explicitly retire stale direct `Ctrl+q`, `Alt+c`, `Ctrl+Shift+c` on reload as well as clean startup. Replace rather than comment out `c`, `C`, `Ctrl+c`, `Ctrl+w`, `q`, `Q`, `u`. Keep native confirmed `x`/`&` as compatibility paths, not new instant kills. Remove obsolete contradictory close-ladder instructions. `Ctrl+t` and `Shift+t` cover deliberate extraction, not c. Never allow the old post-TPM `unbind u`, reset file, or plugin init to undo new bindings. Check actual load order. Guard against accidental key repeat.

### Live undo, expiry and commit

- Closing removes the object from normal work immediately; don't just spread panes across the user's tabs, confirm before closing, kill then respawn, or use remain-on-exit. Keep the original live PTYs, unsaved editor buffers, shell jobs and connections during retention. An internal detached holding session for moved panes/windows and a marked original session switched away from for session closes is one approach. Use tmux native operations; preserve identity, not names. Don't create fake shells that trigger the user's new-session/lazygit hooks. No persistent daemon or new dependency needed.
- Promote last pane to window and last window to session, with the effective scope's grace period. If no other usable session exists, give the client a safe landing workspace so undo remains available. Don't silently take work away from other clients or destroy shared/grouped/linked work; refuse unsupported cases with a clear message before mutation. Handle failed moves, returning to a pending session, process exit during retention and missing destinations safely. Never auto-destroy newly added work or a target that's no longer the same protected pending object.
- Use stable IDs (socket/server instance, session `$`, window `@`, pane `%`), unique close tokens and deadlines. Use safe synchronization so a stale timer cannot kill a restored, reused or reclosed target, even under rapid input, renumbering, or server restart. Don't use window indices/names as kill targets. Don't leak private state between servers/clients. If using external state keep it private, runtime-only, self-cleaning. Fail safe if validation fails. A tmux close destroys the tmux object; don't perform broad process kills.
- Undo and commit use the same most-recent-first stack. Undo the exact live object; preserve previous window placement, neighboring pane, split orientation/ratio, zoom and focus where feasible without overwriting layout changes since close. Avoid losing work if the parent was closed too. Commit targets only the recorded item, regardless of focus. If pending target expired or disappeared while handling a key, no fallback to another target. Empty stack is a harmless no-op with feedback. Normal process exits are not new soft closes. Expiration runs without further keypresses. Don't let holding objects show up as ordinary entries in the custom Switch picker or its deep search; filter other local browse paths where supported. Prevent automatic hooks, session history and startup restore from accidentally treating holding space as real work to the extent possible without modifying persistence configuration or vendored code. Document residual limits.

### Fast path, not permanent shortcuts

For the first **3 seconds AND only the very next input** after soft-close, allow unprefixed `Alt+u` to undo and unprefixed `Shift+q` (capital Q) to commit that exact close. Show a brief visible hint. Any unrelated input immediately ends this opportunity and must be processed normally exactly once, including an ordinary letter, custom root keys, clipboard/TUI shortcuts and the Neovim-aware C-Space leader. Expiry returns normal input even if idle. Only affect the initiating client. Never permanently steal a root shortcut. Don't confuse root Alt+u with **Prefix+Alt+u**, which remains TPM cleanup. Use a transient client key table with a tested fallback (`Any` and native redispatch if appropriate); tmux can drop an unmatched key, and a stale timeout must not reset a later prefix/table. The prefixed u/Q remain available throughout retention. No automatic kill of whatever is now focused.

Add compact feedback integrated with the existing Tubular status/message setup: pending count, kind/name, remaining time, undo and commit hints; quick hints only while armed. Clear it when empty. Preserve voice output, clock, current path and styling. Avoid expensive per-render shell polling. No hidden long-lived temporary key traps.

### Complete and preserve the previous work

Audit the existing changes; fix real regressions, don't redo working features. Ensure there is a usable route for every displaced action:

- `e` thumbs; `Ctrl+e` fzf-url (2,000-line history, current popup settings). tmux-restore replaced tmuxresume, on top of Resurrect/Continuum. Keep TPM `U` and `Alt+u`, `Ctrl+s` save, `Alt+r` restore, `R` rename session. Reserve `Ctrl+u` for separate historical recovery if ever needed; no fake picker or full-server restore as undo. Don't change persistence hooks, startup, services, data or plugin order.
- `t` new window in current dir, no forced name. `Ctrl+t` break into directory-named window. `Shift+t` move pane to another session via `scripts/pane-to-session.sh`. Keep `N`, `!`, `g`, `Ctrl+g`. `w` window tree, `W` and `S` session tree, `Alt+w` expanded tree with panes. `"` stays window picker; `%` unchanged. Keep Tab/Shift+Tab, f/F and d/D. `b` SessionX, `O` HTML capture, `Ctrl+h` region.
- Backspace previous pane; Ctrl+Backspace previous active window; Shift+Backspace relevant session; Ctrl+Shift+Backspace history picker. Preserve `;`, `L`, `E`, `Z`, Ctrl+F9/F10. Distinguish injected CSI-u tests from physical keyboard verification.
- Plain `v` side by side and `s` stacked in current directory. Auto-pane on Enter family only: smart Enter, Ctrl+Enter reverse retaining original focus and Ctrl+Shift+Enter reverse with new-pane focus, existing lazygit conditions. No duplicate plugin init or unintended Alt+Enter. Preserve `\` pane-flip binding. Its separate tiny-layout edge case is not part of this task.
- Preserve custom leader routing: `prefix None` plus root C-Space, Neovim first press sends C-w, fast double Neovim, fast triple Switch, slow double tmux prefix. Both Switch entry points must work through executable `scripts/switch-popup.sh` and Bash with correct socket/client/pane quoting and existing sizes. Preserve deep search and session creation. Keep copy mode, encoder, repeat tables, pane navigation, resize, zoom, Pi and other plugin operations. Don't rebuild the picker, redesign Hyprland or do unrelated cleanup.

## Completion gate — test behavior, not just table entries

Build helpers and test them **before** replacing the existing bindings. Put replacements into the active config together, not across future phases. Include a repeatable isolated regression test or harness in the project for the critical lifecycle. Test a fresh load, migration with old keys prebound, and two reloads. Earlier testing found that just commenting out old bindings left `M-c`, `C-c` and `C-S-c` live on migration. Diff effective key tables to rule out surprises. Use real PTY key events for fast actions and routing, not just script calls. Use shortened test timeouts when practical, but production defaults must be 3/15/30/60 seconds.

Demonstrate: each scope disappears immediately and restores the SAME process and ID; commit and unattended expiry destroy only the intended target; stacked closes unwind in correct order; expired, undone or reclosed targets and old timers cannot hurt other work; last-pane/window promotions, final-session landing, renumbering, invalid/changed/shared targets, and empty undo/commit behave safely. Test `Ctrl+w`, `q q/w/s`, cancel, display-panes, quick Alt+u/Q, unrelated first key delivered exactly once, Ctrl+Space immediately after close, quick timeout and delayed prefixed actions. Smoke-test the earlier families. Verify status appears and clears. Never test destruction against a real workspace.

If any operation can't be implemented safely, don't silently leave a dead shortcut or a dangerous fallback. Preserve working paths, report the specific blocker and do not claim success. Finish with a concise changed-files list, actual keymap, evidence of tests, any limitations and manual activation steps. No live reload. The goal is a usable end-to-end keymap, not another phase handoff.