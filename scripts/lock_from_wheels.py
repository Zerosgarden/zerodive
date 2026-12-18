"""Writes requirements.lock from the verified wheels in build/wheels: every package pinned by version AND by the
SHA-256 of exactly the wheel that scripts/verify_wheels.py checked against PyPI (pip then installs with
--require-hashes, so nothing else can slip in).

Usage:  python3 -I scripts/lock_from_wheels.py      (after downloading + verifying the wheels)
"""
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEADER = """# Exact versions embedded in the app, each pinned by the SHA-256 of the wheel that was verified against
# PyPI (scripts/verify_wheels.py). pip installs them with --require-hashes. Regenerate when
# brain/requirements.txt changes: download into build/wheels, verify, then rerun the generator in
# scripts/lock_from_wheels.py.
"""


def main():
    wheels = sorted((ROOT / "build" / "wheels").glob("*.whl"))
    if not wheels:
        raise SystemExit("no wheels in build/wheels")
    lines = [HEADER]
    for w in wheels:
        name, version = w.name[:-4].split("-")[:2]
        name = re.sub(r"[-_.]+", "-", name).lower()
        digest = hashlib.sha256(w.read_bytes()).hexdigest()
        lines.append(f"{name}=={version} \\\n    --hash=sha256:{digest}")
    (ROOT / "requirements.lock").write_text("\n".join(lines) + "\n")
    print(f"✓ {len(wheels)} packages pinned in requirements.lock")


if __name__ == "__main__":
    main()
