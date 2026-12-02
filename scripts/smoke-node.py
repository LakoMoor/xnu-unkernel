#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Boot the built images and verify the interactive root shell and neofetch."""
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
CHECK = b"uname -s; bash --version | head -1; neofetch --stdout; print $ZSH_VERSION XNU_SMOKE_OK\n"
EXPECTED = (b"\nDarwin\r", b"GNU bash, version 5.2", b"OS: XNU unkernel", b"MiB", b"5.9 XNU_SMOKE_OK")


def main():
    command = [os.environ.get("NODE", "node"), "host/node.mjs", "--seed",
               os.environ.get("XNU_SMOKE_SEED", "1"), "--", *sys.argv[1:]]
    with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as guest, selectors.DefaultSelector() as selector:
        selector.register(guest.stdout, selectors.EVENT_READ)
        deadline = time.monotonic() + 180
        output = bytearray()
        sent = False
        try:
            while time.monotonic() < deadline and selector.select(max(0, deadline - time.monotonic())):
                chunk = os.read(guest.stdout.fileno(), 4096)
                if not chunk:
                    break
                output.extend(chunk)
                if not sent and b"localhost# " in output:
                    guest.stdin.write(CHECK)
                    guest.stdin.flush()
                    sent = True
                if all(value in output for value in EXPECTED):
                    print("XNU booted and ran zsh, Bash and neofetch")
                    return
                if b"panic(caller" in output or b"xnu: trap:" in output:
                    break
            sys.stderr.buffer.write(output)
            raise SystemExit("Node smoke test failed")
        finally:
            if guest.poll() is None:
                guest.terminate()
                guest.wait()


if __name__ == "__main__":
    main()
