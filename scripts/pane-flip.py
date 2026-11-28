#!/usr/bin/env python3
"""Flip the split direction of the active pane.

tmux keeps each window's layout as a tree of cells. A node is either "h"
(children side by side -- the `[...]` of the old layout string) or "v"
(children stacked -- the old `{...}`). This flips the type of the ONE node
that directly contains the active pane, so the pane and its siblings change
orientation while keeping their order and their share of the split axis: a
60/40 side-by-side split becomes a 60/40 stacked one. Pressing again flips
back. With a single pane there is nothing to flip. A zoomed pane is
unzoomed by tmux when the new layout is applied; floating panes are refused.

tmux 3.8+ only (JSON layouts). tmux re-checks that a supplied layout tiles
exactly, so the geometry is recomputed here rather than left to chance.

usage: pane-flip.py <socket_path> <pane_id>
Problems are reported in the tmux message line; nothing is printed on stdout.
"""
import json
import subprocess
import sys

SEP = 1  # border line between two tiled siblings


def tmux(sock, *args):
    p = subprocess.run(("tmux", "-S", sock) + args, capture_output=True, text=True)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def is_leaf(node):
    return node.get("t") == "p"


def leaves(node):
    if is_leaf(node):
        yield node
    else:
        for child in node["c"]:
            yield from leaves(child)


def find_parent(node, idx):
    """The node whose DIRECT children include the pane with window index idx."""
    if is_leaf(node):
        return None
    if any(is_leaf(c) and c.get("i") == idx for c in node["c"]):
        return node
    for child in node["c"]:
        found = find_parent(child, idx)
        if found is not None:
            return found
    return None


def retile(node, w, h):
    """Fit node into the w x h box, sharing the split axis between its
    children in the proportions they already have."""
    node["w"], node["h"] = w, h
    if is_leaf(node):
        return
    axis, cross = ("w", "h") if node["t"] == "h" else ("h", "w")
    kids = node["c"]
    avail = node[axis] - SEP * (len(kids) - 1)
    old = [k[axis] for k in kids]
    total = sum(old)
    raw = [avail * o / total for o in old]
    sizes = [int(x) for x in raw]
    # hand the rows/cols lost to rounding to the largest remainders
    by_rem = sorted(range(len(kids)), key=lambda i: raw[i] - sizes[i], reverse=True)
    for i in by_rem[: avail - sum(sizes)]:
        sizes[i] += 1
    for kid, size in zip(kids, sizes):
        kid[axis] = size
        kid[cross] = node[cross]
        retile(kid, kid["w"], kid["h"])


def place(node, x, y):
    node["x"], node["y"] = x, y
    if is_leaf(node):
        return
    for kid in node["c"]:
        place(kid, x, y)
        if node["t"] == "h":
            x += kid["w"] + SEP
        else:
            y += kid["h"] + SEP


def main():
    if len(sys.argv) != 3:
        sys.exit("usage: pane-flip.py <socket_path> <pane_id>")
    sock, pane = sys.argv[1], sys.argv[2]

    def ask(fmt):
        return tmux(sock, "display-message", "-p", "-t", pane, fmt)

    def say(msg):
        tmux(sock, "display-message", "-t", pane, "-d", "2500", "flip: " + msg)

    rc, out, err = ask("#{window_id}\t#{pane_index}\t#{window_layout}")
    if rc:
        say(err or "cannot find pane")
        return 1
    win, idx, layout = out.split("\t", 2)
    doc = json.loads(layout)
    root = doc["L"]

    if is_leaf(root):
        say("only one pane in this window")
        return 1
    if any("z" in leaf for leaf in leaves(root)):
        say("floating panes are not supported")
        return 1

    parent = find_parent(root, int(idx))
    if parent is None:
        say("pane not found in layout")
        return 1

    parent["t"] = "v" if parent["t"] == "h" else "h"
    # the children's share of the OLD split axis becomes their share of the
    # new one: swap extents so retile() reads the ratio from the right axis
    for kid in parent["c"]:
        kid["w"], kid["h"] = kid["h"], kid["w"]
    retile(root, root["w"], root["h"])
    place(root, root["x"], root["y"])

    if any(leaf["w"] < 1 or leaf["h"] < 1 for leaf in leaves(root)):
        say("window is too small to flip this split")
        return 1

    rc, _, err = tmux(sock, "select-layout", "-t", win,
                      json.dumps(doc, separators=(",", ":")))
    if rc:
        say(err or "tmux rejected the layout")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
