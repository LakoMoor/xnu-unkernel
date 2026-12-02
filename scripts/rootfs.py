#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Assemble the XNU root filesystem from the built guest programs."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ports", type=Path, default=ROOT / "build/guest-ports")
    parser.add_argument("--output", type=Path, default=ROOT / "build/rootfs.cpio")
    args = parser.parse_args()
    ports = args.ports.resolve()
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="rootfs-", dir=output.parent) as tmp:
        tmp = Path(tmp)
        stage = tmp / "root"
        for directory in ("bin", "dev", "etc", "root", "sbin", "tmp", "usr/bin", "usr/lib", "usr/sbin", "var"):
            (stage / directory).mkdir(parents=True)
        (stage / "tmp").chmod(0o1777)

        busybox = ports / "busybox"
        for source, destination in (
            (busybox / "busybox", "bin/busybox"),
            (ports / "bash/bash", "bin/bash"),
            (ports / "zsh/Src/zsh", "bin/zsh"),
            (ports / "neofetch/neofetch", "usr/bin/neofetch"),
        ):
            shutil.copyfile(source, stage / destination)
            (stage / destination).chmod(0o755)
        for link in (busybox / "busybox.links").read_text().splitlines():
            if link not in ("/bin/sh", "/bin/busybox", "/sbin/sysctl", "/usr/sbin/sysctl"):
                applet = stage / link.lstrip("/")
                applet.parent.mkdir(parents=True, exist_ok=True)
                applet.symlink_to(os.path.relpath(stage / "bin/busybox", applet.parent))
        (stage / "bin/sh").symlink_to("bash")

        cc = ROOT / "scripts/xnu-cc"
        for source, destination in (("init/init.c", "sbin/launchd"), ("tools/sysctl.c", "usr/sbin/sysctl")):
            subprocess.run([cc, "-O2", "-o", stage / destination, ROOT / "userland" / source], check=True)

        (stage / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/zsh\n")
        (stage / "etc/group").write_text("wheel:x:0:root\n")

        image = tmp / output.name
        subprocess.run([sys.executable, ROOT / "scripts/mkinitrd.py", stage, image], check=True)
        image.replace(output)
    print(output)


if __name__ == "__main__":
    main()
