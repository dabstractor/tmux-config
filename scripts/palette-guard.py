#!/usr/bin/env python3
"""palette-guard — regenerate tmux-2html's palette cache from alacritty.toml.

Why this exists: tmux-2html caches the terminal palette once and only
re-queries when the cache file is MISSING. Worse, an OSC 4 query from inside
tmux is answered by TMUX's own frozen palette copy (cached at client attach,
never refreshed on theme change), so "re-syncing" through a pane or popup
returns stale colors with a confident 256/256. This bit us on 2026-12-28:
a July-era palette rendered kanagawa diff green as olive #b5bd68.

The only ground truth is alacritty's own config, so we build the 256-entry
table straight from it:

  idx 0-15   [colors.normal] / [colors.bright]
  idx 16-255 standard xterm cube + grayscale, then [[colors.indexed_colors]]
             overrides applied on top (kanagawa redefines 16/17)
  fg         read live from tubular's @_tubular_fg (what default text actually
             renders as in active panes, where captures happen)
  bg         [colors.primary].background (#1F1F28)

Regenerates only when alacritty.toml's mtime changes. Silent unless the cache
actually changed. Run with --force to rebuild regardless of the stamp.
"""

import hashlib
import os
import re
import subprocess
import sys

TOML = os.path.expanduser("~/.config/alacritty/alacritty.toml")
CACHE_DIR = os.path.expanduser("~/tmux-2html")   # path the installed binary resolves
CACHE = os.path.join(CACHE_DIR, "palette")
STAMP = os.path.expanduser("~/.cache/tmux-2html/palette-guard.stamp")

ORDER = ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white")


def hex_rgb(h: str) -> str:
    h = h.lstrip("#").removeprefix("0x")
    return " ".join(str(int(h[i:i + 2], 16)) for i in (0, 2, 4))


def parse_toml():
    colors, overrides = {}, {}
    section, pending_idx = None, None
    with open(TOML) as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if s.startswith("[["):
                section, pending_idx = "indexed", None
                continue
            if s.startswith("["):
                section = s.strip("[]").split(".")[-1]
                continue
            m = re.match(r'(\w+)\s*=\s*"0x([0-9a-fA-F]{6})"', s)
            if m:
                key, val = m.group(1), m.group(2).lower()
                if section == "indexed":
                    if key == "color" and pending_idx is not None:
                        overrides[pending_idx] = val
                elif section in ("normal", "bright", "primary"):
                    colors[(section, key)] = val
                continue
            m = re.match(r"(\w+)\s*=\s*(\d+)\s*$", s)
            if m and section == "indexed" and m.group(1) == "index":
                pending_idx = int(m.group(2))
    return colors, overrides


def build_table(colors, overrides):
    rows = []
    for i in range(16):
        half, key = ("normal", "bright")[i >= 8], ORDER[i % 8]
        rows.append(hex_rgb(colors.get((half, key), "000000")))
    for i in range(16, 232):                      # xterm 6x6x6 cube
        r, g, b = (i - 16) // 36 % 6, (i - 16) // 6 % 6, (i - 16) % 6
        cube = lambda c: 0 if c == 0 else 55 + 40 * c
        rows.append(f"{cube(r)} {cube(g)} {cube(b)}")
    rows += [f"{8 + 10 * (i - 232)} {8 + 10 * (i - 232)} {8 + 10 * (i - 232)}" for i in range(232, 256)]
    for idx, val in overrides.items():
        if 0 <= idx < 256:
            rows[idx] = hex_rgb(val)
    return rows


def main():
    force = "--force" in sys.argv
    mtime = str(os.path.getmtime(TOML))
    if not force and os.path.exists(STAMP) and open(STAMP).read() == mtime:
        return 0

    colors, overrides = parse_toml()
    rows = build_table(colors, overrides)

    fg = None
    try:
        opt = subprocess.run(["tmux", "show", "-gv", "@_tubular_fg"],
                             capture_output=True, text=True, check=True).stdout.strip()
        if re.fullmatch(r"#[0-9a-fA-F]{6}", opt):
            fg = hex_rgb(opt)   # tubular's active-pane default fg — what captures actually see
    except Exception:
        pass
    if fg is None:
        fg = hex_rgb(colors.get(("primary", "foreground"), "dcd7ba"))
    bg = hex_rgb(colors.get(("primary", "background"), "1F1F28"))

    body = (f"# tmux-2html palette (built from alacritty.toml by palette-guard)\n"
            f"fg {fg}\nbg {bg}\n" + "".join(f"{i} {r}\n" for i, r in enumerate(rows)))

    before = hashlib.md5(open(CACHE, "rb").read()).hexdigest() if os.path.exists(CACHE) else None
    if before != hashlib.md5(body.encode()).hexdigest():
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = CACHE + ".tmp"
        with open(tmp, "w") as f:
            f.write(body)
        os.replace(tmp, CACHE)                    # same rename pattern the plugin uses
        if before is not None:
            subprocess.run(["tmux", "display-message",
                            "tmux-2html: palette rebuilt from alacritty.toml (theme change)"],
                           check=False)

    os.makedirs(os.path.dirname(STAMP), exist_ok=True)
    with open(STAMP, "w") as f:
        f.write(mtime)
    return 0


if __name__ == "__main__":
    sys.exit(main())
