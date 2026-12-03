#!/usr/bin/env python3
"""Fills Omarchy's shell.toml template from a theme's colors.toml, enough for
tools/look.sh. Usage: theme_shell.py <omarchy-path> <theme-dir> <out-dir>"""
import os
import re
import shutil
import sys
import tomllib

omarchy, theme, out = sys.argv[1:4]
os.makedirs(out, exist_ok=True)
for name in os.listdir(theme):
    src = os.path.join(theme, name)
    if os.path.isfile(src):
        shutil.copy(src, os.path.join(out, name))
with open(os.path.join(theme, "colors.toml"), "rb") as fh:
    colors = tomllib.load(fh)
if os.path.exists(os.path.join(theme, "shell.toml")):
    sys.exit(0)


def hexrgb(h):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def sub(match):
    parts = match.group(1).split()
    if parts[0] == "mix":
        a, b, pct = hexrgb(colors[parts[1]]), hexrgb(colors[parts[2]]), float(parts[3].rstrip("%")) / 100
        return "#" + "".join("%02x" % round(x * pct + y * (1 - pct)) for x, y in zip(a, b))
    if parts[0] == "shell_gradient":
        return colors.get(parts[2], "#ffffff")
    return colors.get(parts[0], colors.get("color1", "#ff0000") if parts[0] == "red" else "#ffffff")


with open(os.path.join(omarchy, "default", "themed", "shell.toml.tpl")) as fh:
    text = re.sub(r"\{\{\s*([^}]+?)\s*\}\}", sub, fh.read())
with open(os.path.join(out, "shell.toml"), "w") as fh:
    fh.write(text)
