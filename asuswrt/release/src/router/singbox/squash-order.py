#!/usr/bin/env python3
"""Group similar BT10 files for XZ packing. Do not change filesystem contents."""
from pathlib import Path
import sys

priorities = {
    "elf": 16000, "lib": 15000, "kernel": 14000, "dict": 13000, "html": 12000,
    "js": 11000, "styles": 10000, "binary": 9000, "text": 8000, "image": 7000,
    "font": 6000, "system": 5000,
}
groups = {
    "kernel": [".ko"], "dict": [".dict"], "html": [".htm", ".html", ".asp", ".xml", ".json"],
    "js": [".js", ".map"], "styles": [".css", ".svg"],
    "image": [".png", ".ico", ".jpg", ".webp", ".gif", ".jpeg"],
    "font": [".ttf", ".woff", ".woff2", ".eot"],
    "system": [".sh", ".rc", ".conf", ".pem", ".config", ".inc"],
}
extensions = {ext: group for group, exts in groups.items() for ext in exts}


def group_for(p):
    with p.open("rb") as f:
        prefix = f.read(128)
    if p.suffix != ".ko" and prefix.startswith(b"\x7fELF"):
        return "lib" if ".so" in p.name else "elf"
    return extensions.get(p.suffix.lower(), "binary" if b"\0" in prefix else "text")


root = Path(sys.argv[1])
for path in sorted(root.rglob("*")):
    name = str(path.relative_to(root))
    if path.is_symlink() or not path.is_file() or any(c.isspace() for c in name):
        continue
    print(name, priorities[group_for(path)])
