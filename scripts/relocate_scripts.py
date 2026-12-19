"""Rewrites the first line of pip's console scripts ("#!/absolute/path/to/python3") into a relocatable header,
so the shipped app contains no path of the build machine. Usage: relocate_scripts.py <python bin dir>"""
import os
import sys

# sh runs the first lines and re-executes the file with the python3 next to it; python sees a harmless string
HEAD = b"#!/bin/sh\n" + b"'''exec' \"$(dirname -- \"$0\")/python3\" \"$0\" \"$@\"\n" + b"' '''\n"

d = sys.argv[1]
for name in sorted(os.listdir(d)):
    f = os.path.join(d, name)
    if os.path.islink(f) or not os.path.isfile(f):
        continue
    with open(f, "rb") as h:
        data = h.read()
    first, _, rest = data.partition(b"\n")
    if not first.startswith(b"#!/") or b"python" not in first:
        continue
    with open(f, "wb") as h:
        h.write(HEAD + rest)
