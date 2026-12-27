#!/usr/bin/env python3
"""Run the same Gitleaks secret scan locally before pushing.

The CI ``secrets-scan`` job runs:

    gitleaks detect --no-git --source . -v --redact --config .gitleaks.toml

on a clean checkout (no node_modules/.next/.venv). This script replicates that
exactly: it stages the files Git would track/send (tracked + untracked,
non-ignored) into a temporary directory, then runs Gitleaks on that copy. If no
``gitleaks`` binary is installed it downloads the pinned release once into
``.tools/`` (git-ignored) and reuses it afterwards.

Usage:
    python scripts/scan_secrets.py              # scan now
    python scripts/scan_secrets.py --download   # download binary if missing
    python scripts/scan_secrets.py --print-cmd  # show the equivalent command
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / ".tools"
GITLEAKS_VERSION = "8.30.1"
CI_ARGS = [
    "detect",
    "--no-git",
    "--source",
    ".",
    "-v",
    "--redact",
    "--config",
    ".gitleaks.toml",
]


def _asset_name() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "windows":
        return f"gitleaks_{GITLEAKS_VERSION}_windows_x64.zip"
    if system == "darwin":
        arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
        return f"gitleaks_{GITLEAKS_VERSION}_darwin_{arch}.tar.gz"
    arch = "arm64" if machine in ("aarch64", "arm64") else "x64"
    return f"gitleaks_{GITLEAKS_VERSION}_linux_{arch}.tar.gz"


def _binary_name() -> str:
    return "gitleaks.exe" if platform.system().lower() == "windows" else "gitleaks"


def find_gitleaks() -> Path | None:
    env_bin = os.environ.get("GITLEAKS_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    local = TOOLS_DIR / _binary_name()
    if local.is_file():
        return local
    found = shutil.which("gitleaks")
    return Path(found) if found else None


def download_gitleaks() -> Path:
    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    asset = _asset_name()
    url = (
        f"https://github.com/gitleaks/gitleaks/releases/download/"
        f"v{GITLEAKS_VERSION}/{asset}"
    )
    archive = TOOLS_DIR / asset
    print(f"Downloading {url}")
    urllib.request.urlretrieve(url, archive)
    target = TOOLS_DIR / _binary_name()
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as zf:
            for member in zf.namelist():
                if Path(member).name == _binary_name():
                    zf.extract(member, TOOLS_DIR)
                    extracted = TOOLS_DIR / member
                    if extracted != target:
                        extracted.replace(target)
                    break
    else:
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                if Path(member.name).name == _binary_name():
                    tf.extract(member, TOOLS_DIR)
                    extracted = TOOLS_DIR / member.name
                    if extracted != target:
                        extracted.replace(target)
                    break
    archive.unlink(missing_ok=True)
    if not target.is_file():
        raise RuntimeError(f"gitleaks binary not found after extracting {asset}")
    if os.name != "nt":
        target.chmod(0o755)
    return target


def _worktree_files() -> list[str]:
    """Tracked + untracked non-ignored files, i.e. what CI sees after commit."""
    proc = subprocess.run(
        ["git", "ls-files", "-z", "-c", "-o", "--exclude-standard"],
        cwd=str(REPO_ROOT),
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "git ls-files failed: "
            + proc.stderr.decode("utf-8", errors="replace").strip()
        )
    files = [p for p in proc.stdout.decode("utf-8", errors="replace").split("\0") if p]
    return [p for p in files if (REPO_ROOT / p).is_file()]


def stage_worktree(dest: Path) -> int:
    count = 0
    for rel in _worktree_files():
        src = REPO_ROOT / rel
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(src, target)
            count += 1
        except OSError as exc:
            print(f"warning: could not stage {rel}: {exc}", file=sys.stderr)
    return count


def run_scan(binary: Path) -> int:
    with tempfile.TemporaryDirectory(prefix="sayvors-gitleaks-") as tmp:
        staging = Path(tmp)
        count = stage_worktree(staging)
        print(f"Scanning {count} tracked/untracked files (git-ignored dirs excluded)")
        cmd = [
            str(binary),
            "detect",
            "--no-git",
            "--source",
            str(staging),
            "-v",
            "--redact",
            "--config",
            str(staging / ".gitleaks.toml"),
        ]
        proc = subprocess.run(cmd, cwd=str(staging))
        return proc.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="download gitleaks if missing")
    parser.add_argument("--print-cmd", action="store_true", help="print command and exit")
    args = parser.parse_args()

    if args.print_cmd:
        print(f"gitleaks {' '.join(CI_ARGS)}")
        return 0

    binary = find_gitleaks()
    if binary is None:
        if not args.download:
            print(
                "gitleaks not found (checked GITLEAKS_BIN, .tools/, and PATH). "
                "Re-run with --download to fetch it once into .tools/.",
                file=sys.stderr,
            )
            return 2
        binary = download_gitleaks()
    return run_scan(binary)


if __name__ == "__main__":
    sys.exit(main())
