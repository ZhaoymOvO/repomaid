#!/usr/bin/env python3
"""Deploy Ubuntu packages needed by the PySide6 AppImage into an AppDir."""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path

UBUNTU_ARCHIVE = "https://archive.ubuntu.com/ubuntu/"
UBUNTU_SUITE = "resolute"

INCLUDE = [
    "python3-pyside6.qtcore",
    "python3-pyside6.qtgui",
    "python3-pyside6.qtsvg",
    "python3-pyside6.qtwidgets",
    "qt6-qpa-plugins",
    "qt6-svg-plugins",
]

# Keep in sync with appimagebuilder.modules.deploy.apt.listings in
# appimage-builder 1.1.0. Those packages are expected from the host system.
DEFAULT_EXCLUDE = [
    "dpkg",
    "debconf",
    "apt",
    "adduser",
    "avahi-daemon",
    "base-files",
    "bind9-host",
    "consolekit",
    "coreutils",
    "dbus",
    "debianutils",
    "fdisk",
    "init-system-helpers",
    "iso-codes",
    "libcap2-bin",
    "libinput-bin",
    "libpam-modules-bin",
    "libpam-runtime",
    "lsb-base",
    "mount",
    "multiarch-support",
    "passwd",
    "shared-mime-info",
    "systemd",
    "systemd-sysv",
    "sysvinit-utils",
    "ucf",
    "util-linux",
    "xdg-user-dirs",
    "fontconfig",
    "fontconfig-config",
    "libdrm*",
    "libegl-*",
    "libegl1*",
    "libegl1-*",
    "libgbm*",
    "libgl1*",
    "libglapi*",
    "libgles*",
    "libglvnd*",
    "libglx*",
    "mesa-*",
    "libx11-*",
    "libxcb-dri2-0",
    "libxcb-dri3-0",
    "libxcb-glx0",
    "libxcb-present0",
    "libxcb-render0",
    "libxcb-shape0",
    "libxcb-shm0",
    "libxcb-xfixes0",
    "libxcb1",
    "x11-common",
    "libwayland-*",
]

# Use the system Python, libc and C/C++ runtime instead of bundling them.
SYSTEM_EXCLUDE = [
    "python3",
    "python3-minimal",
    "python3.*",
    "libpython3-stdlib",
    "libpython3.*-stdlib",
    "libpython3.*-minimal",
    "libc6",
    "libc6-*",
    "libc-bin",
    "libc-gconv-modules-extra",
    "libstdc++6",
    "libgcc-s1",
    "gcc-*-base",
    "zlib1g",
    "zlib1g-*",
    "libcrypt1",
]

EXCLUDE = DEFAULT_EXCLUDE + SYSTEM_EXCLUDE


def find_packages(env: dict[str, str]) -> list[tuple[str, str, str, int]]:
    result = subprocess.run(
        [
            "apt-get",
            "--print-uris",
            "--yes",
            "--no-install-recommends",
            "install",
            *INCLUDE,
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    packages = []
    pattern = re.compile(r"^'([^']+)' (\S+) (\d+)")
    for line in result.stdout.splitlines():
        match = pattern.match(line)
        if not match:
            continue
        _, filename, size = match.groups()
        name, version, arch = filename.removesuffix(".deb").rsplit("_", 2)
        packages.append((name, urllib.parse.unquote(version), arch, int(size)))
    return packages


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("appdir", type=Path)
    parser.add_argument("arch", choices=["amd64", "arm64"])
    args = parser.parse_args()

    appdir = args.appdir.resolve()
    arch = args.arch

    with tempfile.TemporaryDirectory(prefix="repomaid-apt-") as tmp:
        tmp_path = Path(tmp)
        state_dir = tmp_path / "state"
        cache_dir = tmp_path / "cache"
        etc_dir = tmp_path / "etc"
        status_file = state_dir / "status"
        sources_file = etc_dir / "sources.list"
        apt_conf = tmp_path / "apt.conf"
        debs_dir = tmp_path / "debs"

        for path in (
            state_dir / "lists" / "partial",
            cache_dir / "archives" / "partial",
            etc_dir / "apt.conf.d",
            etc_dir / "sources.list.d",
            etc_dir / "preferences.d",
            etc_dir / "trusted.gpg.d",
            debs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
        status_file.touch()

        sources_file.write_text(
            f"deb [arch={arch} trusted=yes] {UBUNTU_ARCHIVE} {UBUNTU_SUITE} "
            "main restricted universe multiverse\n",
            encoding="utf-8",
        )
        apt_conf.write_text(
            f'Dir "{tmp_path}";\n'
            f'Dir::State "{state_dir}";\n'
            f'Dir::State::status "{status_file}";\n'
            f'Dir::Cache "{cache_dir}";\n'
            f'Dir::Etc::Main "{apt_conf}";\n'
            f'Dir::Etc::Parts "{etc_dir / "apt.conf.d"}";\n'
            f'Dir::Etc::SourceList "{sources_file}";\n'
            f'Dir::Etc::SourceListParts "{etc_dir / "sources.list.d"}";\n'
            f'Dir::Etc::PreferencesParts "{etc_dir / "preferences.d"}";\n'
            f'Dir::Etc::TrustedParts "{etc_dir / "trusted.gpg.d"}";\n'
            "Dir::Ignore-Files-Silently false;\n"
            "APT::Install-Recommends false;\n"
            "APT::Install-Suggests false;\n"
            "APT::Immediate-Configure false;\n"
            f'APT::Architecture "{arch}";\n'
            f'APT::Architectures {{"{arch}"; }};\n'
            'Acquire::Languages "none";\n',
            encoding="utf-8",
        )

        env = os.environ.copy()
        env["APT_CONFIG"] = str(apt_conf)
        env["DEBIAN_FRONTEND"] = "noninteractive"

        subprocess.run(["apt-get", "update"], env=env, check=True)
        packages = find_packages(env)
        if not packages:
            raise RuntimeError("apt-get returned no packages")

        selected = [
            package
            for package in packages
            if not any(fnmatch.fnmatch(package[0], pattern) for pattern in EXCLUDE)
        ]
        excluded = len(packages) - len(selected)
        total_mb = sum(package[3] for package in selected) / 1_000_000
        print(
            f"==> Deploying {len(selected)} Ubuntu packages "
            f"({total_mb:.1f} MB; {excluded} system packages skipped)",
            flush=True,
        )

        specs = [f"{name}:{pkg_arch}={version}" for name, version, pkg_arch, _ in selected]
        download = subprocess.run(
            ["apt-get", "download", *specs],
            cwd=debs_dir,
            env=env,
            capture_output=True,
            text=True,
        )
        if download.returncode != 0:
            sys.stderr.write(download.stdout)
            sys.stderr.write(download.stderr)
            raise subprocess.CalledProcessError(download.returncode, download.args)

        debs = sorted(debs_dir.glob("*.deb"))
        if len(debs) != len(selected):
            raise RuntimeError(f"expected {len(selected)} .deb files, found {len(debs)}")
        for deb in debs:
            subprocess.run(
                ["dpkg-deb", "-x", str(deb), str(appdir)],
                check=True,
                stdout=subprocess.DEVNULL,
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
