# tmux keymap consolidation — original roadmap

> Superseded by [the complete implementation plan](tmux-keymap-complete.md). The Phase 1 cutoff below is historical, not an instruction for the current session.

You are the implementing Pi agent in `/home/dustin/.config/tmux`. Dustin is watching your interactive session. **Implement Phase 1 now**, not just another plan. Work directly in this project, inspect first, make targeted edits, verify, and report. The complete later roadmap is below so you can preserve its keyspace; Phases 2, 3 and the OS work are NOT authorized for implementation in this pass. Keep this plan as the handoff for future sessions. No need to edit the plan itself or wait for further approval for the scoped Phase 1 changes. If one operation can't safely migrate, leave it intact, continue independent work, and report the specific blocker. Do not hand this off to another model.

## Scope and safety

- This is the user's real, running tmux configuration, and you and the requesting agent are in its panes. Inspect the live tables read-only. Do not reload/source into, rebind, resize, send test keys to, kill or otherwise mutate the user's running server. Test ONLY against a separate disposable tmux server with an explicit unique socket and isolated environment. Leave live activation to Dustin. Never issue an untargeted server shutdown. Do not kill your pane or other agents. No permanent new root bindings.
- There are pre-existing uncommitted changes, including `plugins.conf`, `tmux.conf`, `tmux.reset.conf`, `tubular.conf`, and untracked `scripts/stash-others.sh` and a tmux client log. Inspect the current files and capture your own pre-edit baseline, not just HEAD. Another agent may have edited the files. Preserve all unrelated edits; if a file changes under you, reconcile before editing. No git commit, reset, checkout, stash, clean, plugin installs/updates, vendored plugin edits, or wholesale rewrites. Keep test state in a private temporary directory. Don't leave test processes running.
- tmuxresume was removed and replaced with tmux-restore on top of Resurrect and Continuum. A separate session owns persistence. The Phase 1 follow-up below authorizes key routing only, not changes to persistence behavior, plugin declarations, hooks, startup, service units or data. No restore/save operations during testing. `Prefix+R` is rename-session. No changes to Hyprland, QMK, terminal config, Neovim, or application shortcuts.
- Scope is keymap and closely related initialization/launcher cleanup. Preserve all existing working operations unless specifically moved below. Do not remove aliases just to tidy. Avoid unrelated behavior changes. Use existing tmux/plugin facilities over new scripts where possible. A small common switcher launcher is appropriate. Validate all changes, including the effective bindings after plugin load. Be honest about anything you cannot test.

## Why and conventions

Dustin's Control key is a QMK mod-tap: tapping invokes the terminal leader, holding gives Ctrl. Ctrl is the easiest modifier and the FIRST escalation, not Shift. General model: bare key = primary action, Ctrl = first escalation, Shift = second, Ctrl+Shift = exceptional action, Alt = orthogonal variation. Where appropriate scope goes pane → window → session. Muscle memory beats theoretical symmetry. Windows are like browser tabs; maintain existing Ctrl+Tab/Shift+Ctrl+Tab navigation (root Alt+n/Alt+p in tmux) and keep unprefixed keys available to TUI apps. A lingering Ctrl after leader should not become a new irreversible action. In this document all keys are **after the tmux prefix** unless explicitly labeled root; uppercase letters mean Shift, `C-` means Ctrl, `M-` means Alt.

The leader is NOT a simple stock tmux prefix: startup temporarily uses `C-Space`, then `prefix None` and a custom root C-Space dispatcher. A foreground Neovim receives C-w first; fast double tap goes to Neovim, fast triple invokes Switch, slow double enters tmux prefix, and the pane-local leader state/timing interacts with Neovim. Outside Neovim double prefix opens Switch. Do not simplify, slow down, or replace this mechanism. Preserve Tubular refresh and custom repeat state. Don't confuse plain prefix+Space (explicitly unbound) with prefix+C-Space (Switch).

## Phase 1 — additive migration first, reclamation second

### 1. Establish a baseline and collision audit BEFORE editing

Read `tmux.conf`, `tmux.reset.conf`, `plugins.conf`, `repeat-keys.conf`, `tubular.conf` as relevant, the invoked scripts (particularly `scripts/switch-or-new.sh`, `scripts/pane-to-session.sh`, `scripts/bind-repeat.sh`), and relevant installed plugin entry points/options. Inspect the actual live binding tables, not just comments. Record a baseline for prefix, root, copy-mode and copy-mode-vi, layout-repeat, swap-repeat and other effective tables. Distinguish old live bindings from what current files will load. Check plugin ownership, last-writer wins, reset behavior, defaults, key encoding aliases and reload idempotence. Treat a plugin's own conflicting assignment as a collision even if a later binding wins. Account for every removed, moved or changed key. Don't override a newly discovered unrelated binding.

Preliminary audit (recheck against current state; these keys are all prefixed):

| Proposed destination | Previously observed | Handling |
| --- | --- | --- |
| Ctrl+e | No effective bind; stale `@livepicker-key C-e` | Clear obsolete dormant settings only if safe; use for fzf-url |
| Ctrl+t | Free (old commented theme bind) | Extract to directory-named window |
| Ctrl+u | Free | Destination for a distinct restore action, if present; see follow-up |
| Ctrl+Backspace, Shift+Backspace, Ctrl+Shift+Backspace | Free in table | Independently verify decoding before relying on them; preserve old routes |
| Space | Explicitly unbound by reset | Additional display-panes shortcut |
| Shift+q | Free | Reserve pending-close commit |
| Ctrl+Shift+t | Free | Leave available for possible browser-style recovery |
| Alt+w | Free | Fully expanded native tree |
| u | fzf-url | Relocate first, then reserve undo |
| Shift+w | Move pane to another session | Relocate first, then session tree |
| Shift+t | Break out pane, name after directory | Relocate first, then move pane to another session |
| Shift+e | Session history picker | Preserve as compatibility alias |
| Ctrl+w | Immediate kill-window | Preserve in Phase 1; NOT a free picker binding |
| q | Display pane numbers | Keep until Phase 2 |
| R | Rename session | Preserve |
| U, Alt+u | TPM update and cleanup respectively in live table; reported restore collision on Alt+u | Keep TPM keys; root quick undo is separate |

The selected workspace design is **Option B** below. Option A (w windows, Ctrl+w sessions, Shift+w panes) was considered but rejected for now because Ctrl+w is established window-close muscle memory. Don't silently implement A.

### 2. Extraction family `e`

- `e`: preserve tmux-thumbs visible-screen hint/copy behavior, unique matches and current clipboard behavior.
- `Ctrl+e`: move tmux-fzf-url here from `u` using `@fzf-url-bind 'C-e'`. Preserve its 2,000-line scrollback history, popup dimensions, border/prompt styling, and actions. Remove obsolete `@livepicker-*` configuration only if confirmed unused (loader was commented out). No plugin source changes.
- `u`: leave unassigned for Phase 2 undo. Ensure old URL binding does not remain on reload: changing a plugin option alone may leave its previous key behind. Don't blindly unbind someone else's new `u` assignment. Check both clean boot and migration from the old map.
- Defer uppercase tmux-thumbs hints for contextual URL/path opening; don't change current uppercase/multi-selection behavior. Future idea: lowercase copies, uppercase safely opens recognized URLs or paths, Space multi-selects, Ctrl+e searches deeper history. Captured text must never be executed as a shell command.

### 3. Tab creation and pane extraction `t` — migrate before reusing W

- `t`: keep the CURRENTLY EFFECTIVE `new-window -c "#{pane_current_path}"` behavior, no additional explicit name. There were two competing definitions, one naming it and a later one without naming. Consolidate to one authoritative binding without changing runtime behavior.
- `Ctrl+t`: move the current `T` behavior here: break the pane into its own window and preserve the existing directory-based naming expression/semantics. Verify it works, including paths with spaces.
- `Shift+t` (`T`): move current `W` here: move pane to a new window in another session via existing `scripts/pane-to-session.sh` popup. Preserve popup dimensions, destination selection, client/socket and stable session/window/pane targeting, cancellation, and any breakout/hook protection. Update binding notes/comments that refer to the old key.
- Keep `N` (break pane and prompt for name including logic for user-named windows), `!` (plain break), `g` (zoxide new window), `Ctrl+g` (lazygit popup), and all existing split/rename behavior. `Ctrl+Shift+t` stays free. This releases `W` without losing an operation.

### 4. Workspace browsing `w` — Option B, preserve Ctrl+w

Use native `choose-tree` variants as views of one interface, not a new picker. `w` is for browsing structure, double prefix for searching.

- `w`: retain window-level tree (`choose-tree -Zw` currently).
- `Shift+w` (`W`): session-level tree, equivalent to the existing `S` behavior (`choose-tree -s`), after moving old W to Shift+t.
- `Alt+w`: fully expanded native tree including panes; use the installed version's correct expansion semantics and check behavior, not just command syntax.
- `Ctrl+w`: keep existing `kill-window` verbatim in Phase 1. Phase 2 should make it a soft-window-close alias. Never test this against live work.
- Keep `S` as compatibility alias. Preserve `"` as a window picker alongside `w`. Preserve `Tab` and `Shift+Tab` floating switchers, `f` native find-window, `F` tmux-fzf, `d` Pi picker, `D` clients, and double-prefix universal fzf search. Don't remove complementary entry points during the migration.

### 5. Return/history family — Backspace

- `Backspace`: retain previous pane (`last-pane`). Keep `;` too.
- `Ctrl+Backspace`: previous active window (`last-window`, not previous by index).
- `Shift+Backspace`: previous RELEVANT session via tmux-session-history's existing `L` behavior, not native switch-client -l.
- `Ctrl+Shift+Backspace`: same session history picker as `E`. Reuse existing plugin implementation/context rather than duplicating history state. Keep `L` and `E` functional, including relevance tracking, and `Z` for native last-session. Keep `Ctrl+F9` and `Ctrl+F10` back/forward.
- Check that all four chords can be independently represented/decoded. tmux table availability alone is not proof Alacritty/QMK sends distinct sequences. Use isolated PTY tests where possible. Never steal input from a real client. If a chord demonstrably aliases or conflicts, skip it and report. If physical delivery can't be verified, preserve all old paths, mark that part unverified, and give the user a short manual check. Don't change terminal settings.

### 6. Prepare Phase 2 without partially implementing it

- Add plain `Prefix + Space` as a second `display-panes` shortcut. Ensure reset and plugin load order don't erase it. Keep `q` displaying pane numbers until the quit table actually exists.
- Reserve `u`, `Shift+q` and optionally `Ctrl+Shift+t` as free prefix keys, not placeholders intercepting input. `Ctrl+u` is for recovery as described below. Do not bind root Alt+u or root Q in Phase 1.
- Leave the entire current `c` ladder unchanged, including `c` break-pane -d, `C` kill-pane, `Ctrl+c` stash-others, `Alt+c` kill-window, `Ctrl+Shift+c` kill other panes. Leave `Ctrl+q`, `Ctrl+w`, `x`, `&` and their existing actions alone for now. No lifecycle operations, holding session or timer in Phase 1. Keep the system usable between phases.

### 7. Related configuration cleanup, preserving behavior

- One authoritative `t` as above. Clean up stale comments related to moved operations. Don't make broad cosmetic changes.
- Investigate duplicate initialization: thumbs, auto-pane and zoom-navigation were manually run in `plugins.conf` AND declared through TPM. Ensure one authoritative initialization path per affected plugin where safe. Protect cold startup, reload, timing, custom hooks, `@auto-pane-*` geometry gating, post-TPM overrides, plugin options and ordering, and actual working pane navigation. Don't blindly remove manual runs or change persistence plugin order. If deduplication can't be made safe with evidence, defer that item and explain. No installs, downloads, builds or updates of plugins.
- `Alt+Enter` currently returns because auto-pane runs again after the explicit pre-TPM unbind. Respect the documented intent to disable the plugin's default reverse shortcut, preferably via a supported plugin option plus safe cleanup of its known stale binding, or final post-load resolution. Preserve `Enter` smart split, `Ctrl+Enter` reversed split retaining original focus, `Ctrl+Shift+Enter` reversed split with new pane focus, and existing conditional lazygit behavior. Keep `v` (side by side) and `s` (stacked) as native current-directory splits without auto-pane. Leave `%` and `"` alone. Account explicitly for removal of the unintended Alt+Enter alias; do not drop a different user's action if it changed. The reverse-split operations must remain available.
- SessionX and tmux-2html both default to `O`. Live `O` belongs to full HTML capture, `Ctrl+h` region capture. Keep them. Make SessionX ownership explicit without removing the plugin: use a supported way of avoiding its collision or give it a verified free prefixed key, documenting any new binding; if that's not safe leave behavior intact and flag. No new root key or speculative plugin retirement.
- Unify the two Switch entry points. The normal double-prefix launch was a 75% × 30% centered popup through `sh`, the Neovim fast triple a 90% × 75% centered popup executing the script directly. `scripts/switch-or-new.sh` explicitly requires Bash (arrays, `[[ ]]`, `$'...'`, here strings etc.). Use one shared authoritative launcher with a consistent Bash invocation, proper quoting and explicit socket, client, and source pane captured in the binding's context. Avoid relying on command aliases expanding inside nested tmux if-shell branches. Keep existing sizing per entry point as parameters if practical to avoid an unrequested UX change; don't duplicate launch logic. Preserve the exact leader routing, cleanup, escape, timing and refresh behavior. No rewriting the search engine: the picker already lists every pane in every session with live preview, creates sessions on no match or Ctrl+Space, Ctrl+r deep searches visible/scrollback/saved normal screen behind alternate-screen, Backspace returns, Enter switches with zoom preservation or lands in copy search, Esc cancels. Keep all that.
- Fix misleading Shift+arrow documentation: current effective bindings pan the viewport with refresh-client, not move panes. Correct comments, don't change keys. Leave unrelated close-ladder documentation for Phase 2, except references to moved keys. Preserve other existing aliases including `[`/`]` and `{`/`}` swap, Alt+Up/Down and Alt+h/l layout repeats, and copy-mode Y/S. No changes to scroll/encoder, copy-mode, voice, theme, Pi picker, focus hooks, or custom split-direction flip.
- Especially preserve prefix h/j/k/l zoom-aware pane navigation, arrow resize repeats, Ctrl+p/n join adjacent windows, Alt+p/n swap-repeat, root Alt+p/n navigation, z zoom, backslash flip, prefix Ctrl+digits pane selection, numeric windows, `r`/`R` rename window/session, `Ctrl+r` reload, `Alt+r` resurrect, `Ctrl+s` save, TPM keys and the existing clipboard shortcuts. This is keymap consolidation, not a chance to redesign everything.

### 8. Verification and completion

- Capture pre-edit baseline and compare to post-edit effective bindings on an isolated socket. Include all key tables; show a concise before/after delta and explain every removed/replaced action. Test a fresh config, a migration from old bindings, and repeated reloads (including stale plugin binds). Don't rely on git diff alone. A config parse check is useful but not sufficient.
- Keep tests isolated: use a private scratch HOME/XDG and socket/server, avoid leaking live TMUX/TMUX_PANE into nested tmux plugin calls, avoid creating/modifying real user data, disable startup persistence/restore, network, builds, auto-install, user hooks with external effects, and anything that might start agents, open browsers/editors or touch the real clipboard. Use disposable shells, safe fixtures or stubs as needed. Do not run raw production config against the default socket or real side-effecting services. Explain any difference between sandbox and production. Only clean up your own disposable test resources.
- Confirm no unintended root, copy-mode, repeat or Neovim dispatch changes; verify Enter variants, smart split, pane navigation, movement between sessions, extraction and URL pickers, window naming, native browsing views, modified Backspace chords, ordinary and Neovim Switch launch paths, plugin order and no persistence changes. Use actual isolated key events where practical, not just string comparisons. If something needs real keyboard, Git repo, display or plugin integrations that can't be safely exercised, explicitly separate tested from manual follow-up. Don't claim unsupported success.
- Deliver: files changed, final keymap/migrations, collision decisions, validation evidence, anything deferred and concise user steps to activate and verify later. No live reload. Every working operation remains accessible unless explicitly moved/retired above. No binding silently disappears due to plugin order.

## Phase 1 follow-up — recovery

tmux-restore replaced tmuxresume. Keep TPM bindings, including `Prefix+Alt+u`. Reserve `Prefix+u` for undo and use `Prefix+Ctrl+u` for recovery if needed. Future quick undo is unprefixed.

## Phase 2 — reversible close lifecycle (future, DO NOT IMPLEMENT NOW)

Goal: effortless removal with a deliberate barrier to permanent destruction. `remain-on-exit` preserves output of a dead process, not its unsaved in-memory state. Keep processes live temporarily; don't rebuild persistent backups. tmux-restore, Resurrect and Continuum handle persistence and reconstruction, not live undo. Do not assume the removed tmuxresume plugin's recently closed picker exists. Keep full environment restoration separate from live undo.

- `c` soft-close pane, `Ctrl+c` soft-close window, `Shift+c` soft-close session; `Ctrl+w` compatibility alias to soft-close window. Move ordinary `q` display-panes to Space only once the quit table exists. `Prefix q q` kill current pane, `q w` kill current window, `q s` kill current session, Esc cancel. Reconsider old redundant direct kills then, particularly `Ctrl+q` (easy accidental session kill), `Alt+c`, `Ctrl+Shift+c`, `x`, `&`. Stash/spread panes isn't closing; preserve extraction separately. `z` is already zoom.
- `Prefix u` undo latest live close, `Prefix Shift+q` commit latest pending close immediately (not q Enter), `Prefix Ctrl+u` recovery as allocated in the Phase 1 follow-up, not automatically a picker. Optional browser-style `Prefix Ctrl+Shift+t` recovery alias only for a real reopen action. Commit and kill are DIFFERENT: commit destroys the original pending target, never current focus. If no target, do nothing. Use stable IDs, avoid renumbering races, expiry or double-action redirecting to an older object. Most-recent-first stack for undo/commit after several closes; target visible in status. A kill of a tmux object is not a guarantee that a daemonized process has stopped.
- Proposed 3-second post-close next-key opportunity: root `Alt+u` undo, root `Shift+q` commit ONLY as the immediate next key, not throughout retention. On other input exit and process the original key normally exactly once, including leader routing and TUIs; timeout returns normal input. No permanent root interception. Scope by client and handle back-to-back closes and expiry safely. Existing `scripts/bind-repeat.sh` is conceptually related, but prove pass-through; a tmux custom table alone can swallow unmatched keys.
- Proposed live retention: pane 15s, window 30s, session 60s. Close removes from workspace immediately but retains live processes in protected holding storage or pending sessions until undo/commit/expiry. Last pane promotes to window, last window to session; handle last usable session and linked/shared windows safely. Restore placement/focus/zoom/geometry where possible. Keep pending objects out of normal navigation, history, Switch deep searches, pickers and snapshots where feasible. Guard against re-entering a pending session and killing active work. Normal process exits remain normal. Tubular status shows most recent pending target, count, time remaining, undo and commit hints; disappears when empty. No unnecessary full trash manager, pinning, bulk actions or persistent snapshot reimplementation.

## Phase 3 — optional unified switcher (future, DO NOT IMPLEMENT NOW)

Build on `scripts/switch-or-new.sh` only if useful after Phase 1. Keep native `w` browsing vs double-prefix fuzzy search as complementary paradigms. Possible views: panes, windows, sessions, history, pending/closed items, optional historical recovery. Multiple entry points open directly into the right view, Tab/Shift+Tab cycle, Ctrl+r deep search, Ctrl+Space create as typed, Enter switch, Esc cancel. Evaluate redundant picker plugins later without losing Pi-specific status/actions. No new picker plugin required.

## Future Hyprland / QMK parity (reference only)

Dustin is accustomed to Super+Q and expects eventual Hyprland Leader+q to close the focused window. An application tab, compositor window, application quit, and force termination are different operations. Let applications own tab shortcuts. A single q and qq at OS level need careful handling to avoid single-tap latency. Share vocabulary and scope where useful, not exact bindings everywhere. QMK expresses intent; tmux/Hyprland own lifecycle and timers. No OS or firmware edits now.

**Execute Phase 1 only. Keep later phases intact as a roadmap.**
