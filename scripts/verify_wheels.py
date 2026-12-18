"""Verify downloaded Python packages (wheels/sdists) against the SHA-256 digests PyPI publishes.

Usage:  python3 -I scripts/verify_wheels.py <folder>
For every file, https://pypi.org/pypi/<name>/<version>/json is read and the file's SHA-256 is compared with the
digest listed there for exactly that file name. Exit code 0 only if every file matches.
"""
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path


def name_and_version(path):
    n = path.name
    if n.endswith(".whl"):
        parts = n[:-4].split("-")
        return parts[0], parts[1]
    m = re.match(r"(.+)-(\d[^-]*)\.(tar\.gz|zip)$", n)
    return (m.group(1), m.group(2)) if m else (None, None)


def main():
    folder = Path(sys.argv[1])
    files = sorted(p for p in folder.iterdir() if p.suffix in (".whl", ".gz", ".zip"))
    if not files:
        print("no package files found")
        return 2
    bad = 0
    for f in files:
        name, version = name_and_version(f)
        if not name:
            print(f"?? {f.name}: cannot parse name/version")
            bad += 1
            continue
        url = f"https://pypi.org/pypi/{name}/{version}/json"
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                info = json.load(r)
        except Exception as e:  # network or unknown package
            print(f"✗ {f.name}: PyPI lookup failed ({e})")
            bad += 1
            continue
        expected = next((u["digests"]["sha256"] for u in info.get("urls", []) if u.get("filename") == f.name), None)
        actual = hashlib.sha256(f.read_bytes()).hexdigest()
        if expected and expected == actual:
            continue
        print(f"✗ {f.name}: digest {'missing on PyPI' if not expected else 'MISMATCH'}")
        bad += 1
    print(f"{'✓' if not bad else '✗'} {len(files) - bad}/{len(files)} packages match PyPI")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
