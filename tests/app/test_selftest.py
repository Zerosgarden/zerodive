"""The native app's pure safety checks (`App --selftest`): word matching incl. languages without spaces, payment
pages, blocked sites, control characters, terminals, Return policy, the brain's environment allow-list, the stdout
line limit, screenshot names, private rotated logs. No window, no permission needed.
Run:  python3 tests/app/test_selftest.py      (after: cd app && swift build)"""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import NAME, SUITE, app_binary, check, summary  # noqa: E402

out = subprocess.run([str(app_binary()), "--selftest"], capture_output=True, text=True, timeout=60,
                     env=dict(os.environ, APP_NAME=NAME, APP_DEFAULTS_SUITE=SUITE, APP_NO_KEYCHAIN="1"))
line = next((z for z in out.stdout.splitlines() if z.startswith("{")), "{}")
results = json.loads(line)
for name, ok in sorted(results.items()):
    check(name, ok)
check("self-test ran (>= 50 checks) and exited 0", len(results) >= 50 and out.returncode == 0, out.returncode)
sys.exit(summary())
