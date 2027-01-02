"""Runs COMMAND and ends it, with everything it started, when it takes longer than SECONDS:

    python3 -I limited.py SECONDS COMMAND...

The exit status is COMMAND's, or 124 when it was ended. For builds that an update starts
(install.sh): a compiler must not run all day on a television."""

import os
import signal
import subprocess
import sys

process = subprocess.Popen(sys.argv[2:], stdin=subprocess.DEVNULL, process_group=0)


def end(*_: object) -> None:
    os.killpg(process.pid, signal.SIGKILL)


# Whoever ends this script (systemd, the suite's supervisor) means the build.
for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    signal.signal(number, end)
try:
    status = process.wait(float(sys.argv[1]))
except subprocess.TimeoutExpired:
    end()
    process.wait()
    status = 124
sys.exit(status if status >= 0 else 128 - status)
