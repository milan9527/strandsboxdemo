#!/usr/bin/env python3
"""Stage pinned Box 0.3.3 and the project's policy files."""
import argparse
from pathlib import Path
import re
import shutil
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.3.3"
ASSET = f"box-cli-v{VERSION}-aarch64-unknown-linux-gnu.tar.gz"


def prepare(region):
    if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d+", region):
        raise ValueError("Invalid region")
    checksums = urllib.request.urlopen(
        f"https://github.com/strands-agents/box/releases/download/v{VERSION}/SHA256SUMS.txt", timeout=30
    ).read().decode()
    matches = [line.split()[0] for line in checksums.splitlines()
               if len(line.split()) == 2 and line.split()[1] == ASSET]
    if len(matches) != 1 or not re.fullmatch(r"[a-fA-F0-9]{64}", matches[0]):
        raise ValueError("Missing or invalid official checksum")
    target = ROOT / "app/.box-dist"
    target.mkdir(parents=True, exist_ok=True)
    profile = (ROOT / "box/profile.toml").read_text().replace('"us-east-1"', f'"{region}"')
    (target / "profile.toml").write_text(profile)
    for policy in (ROOT / "box").glob("*.dw"):
        shutil.copyfile(policy, target / policy.name)
    (target / "box-release.env").write_text(
        f"BOX_REPO=strands-agents/box\nBOX_VERSION={VERSION}\nBOX_ASSET={ASSET}\nBOX_SHA256={matches[0]}\n")
    print(f"Prepared Box {VERSION}: {target}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", default="us-east-1")
    prepare(parser.parse_args().region)
