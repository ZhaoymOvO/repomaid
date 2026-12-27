#!/usr/bin/env python3
"""Deploy Ubuntu PySide6 bindings into the AppImage AppDir."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

UBUNTU_ARCHIVE = "https://archive.ubuntu.com/ubuntu/"
UBUNTU_SUITE = "resolute"

BINDING_PACKAGES = [
    "python3-pyside6.qtcore",
    "python3-pyside6.qtgui",
    "python3-pyside6.qtsvg",
    "python3-pyside6.qtwidgets",
]
RUNTIME_LIBRARY_PREFIXES = ("libpyside6-py3-", "libshiboken6-py3-")


def find_runtime_packages(env: dict[str, str]) -> list[str]:
    result = subprocess.run(
        ["apt-cache", "depends", "python3-pyside6.qtcore"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    packages = []
    for line in result.stdout.splitlines():
        if "Depends:" not in line:
            continue
        dependency = line.split("Depends:", 1)[1].strip()
        if dependency.startswith(RUNTIME_LIBRARY_PREFIXES):
            packages.append(dependency)
    return packages


def prune_bindings(appdir: Path) -> None:
    paths = [
        appdir / "usr/share/doc",
        appdir / "usr/share/lintian",
        appdir / "usr/share/python3",
        appdir / "usr/lib/python3/dist-packages/PySide6/Qt",
        appdir / "usr/lib/python3/dist-packages/PySide6/typesystems",
        appdir / "usr/lib/python3/dist-packages/shiboken6_generator",
        appdir / "usr/lib/python3/dist-packages/shiboken6/lib",
    ]
    for path in paths:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()

    dist_packages = appdir / "usr/lib/python3/dist-packages"
    for path in dist_packages.glob("*.egg-info"):
        shutil.rmtree(path)
    for package in ("PySide6", "shiboken6"):
        package_dir = dist_packages / package
        if not package_dir.is_dir():
            continue
        for path in package_dir.rglob("*.pyi"):
            path.unlink()
        for path in package_dir.rglob("__pycache__"):
            shutil.rmtree(path)

    for path in (appdir / "usr/lib").rglob("libpyside6qml*"):
        if path.is_file() or path.is_symlink():
            path.unlink()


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
        packages = BINDING_PACKAGES + find_runtime_packages(env)
        print(
            f"==> Deploying PySide6 bindings ({len(packages)} packages)",
            flush=True,
        )

        download = subprocess.run(
            ["apt-get", "download", *packages],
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
        if len(debs) != len(packages):
            raise RuntimeError(f"expected {len(packages)} .deb files, found {len(debs)}")
        for deb in debs:
            subprocess.run(
                ["dpkg-deb", "-x", str(deb), str(appdir)],
                check=True,
                stdout=subprocess.DEVNULL,
            )

    prune_bindings(appdir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
