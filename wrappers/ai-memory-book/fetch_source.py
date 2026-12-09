"""Fetch or verify only the checksum-pinned public provider source files."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import urllib.request


ROOT = Path(__file__).resolve().parent
PROVIDER_COMMIT = "38c4b88d9efb908f879e18f7a097aa8bbe15e8a9"


def source_manifest() -> dict:
    manifest = json.loads((ROOT / "source-manifest.json").read_text(encoding="utf-8"))
    if (manifest["repository"] != "Afloat16/AI-Memory-Book"
            or manifest["commit"] != PROVIDER_COMMIT):
        raise ValueError("provider source pin changed")
    for name, expected in manifest["files"].items():
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or str(path) != name:
            raise ValueError("invalid source manifest path")
        if not re.fullmatch(r"[0-9a-f]{64}", expected["sha256"]):
            raise ValueError("invalid source digest")
        if type(expected["bytes"]) is not int or not 0 < expected["bytes"] <= 4_000_000:
            raise ValueError("invalid source size")
    return manifest


def verify(destination: Path) -> dict:
    manifest = source_manifest()
    for name, expected in manifest["files"].items():
        path = destination / name
        if path.is_symlink():
            raise ValueError(f"source must be a regular file: {name}")
        data = path.read_bytes()
        if len(data) != expected["bytes"] or hashlib.sha256(data).hexdigest() != expected["sha256"]:
            raise ValueError(f"source integrity check failed: {name}")
    actual = {p.relative_to(destination).as_posix() for p in destination.rglob("*") if p.is_file()}
    if actual != set(manifest["files"]):
        raise ValueError("source tree contains missing or additional files")
    return {"repository": manifest["repository"], "commit": PROVIDER_COMMIT,
            "verified": True, "files": len(actual),
            "bytes": sum(x["bytes"] for x in manifest["files"].values())}


def fetch(destination: Path) -> dict:
    manifest = source_manifest()
    if destination.exists() and any(destination.iterdir()):
        raise ValueError("source destination must be empty")

    def download(item):
        name, expected = item
        url = f"https://raw.githubusercontent.com/{manifest['repository']}/{PROVIDER_COMMIT}/{name}"
        request = urllib.request.Request(url, headers={"User-Agent": "AI-Memory-Book-pinned-source"})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read(expected["bytes"] + 1)
        if len(data) != expected["bytes"] or hashlib.sha256(data).hexdigest() != expected["sha256"]:
            raise ValueError(f"downloaded source failed integrity check: {name}")
        return name, data

    # The entire selected source tree is under one MB. Validate every response
    # before writing any source; no repository archive/history is downloaded.
    with ThreadPoolExecutor(max_workers=4) as pool:
        downloaded = list(pool.map(download, manifest["files"].items()))
    destination.mkdir(parents=True, exist_ok=True)
    for name, data in downloaded:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return verify(destination)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    result = verify(args.destination) if args.verify_only else fetch(args.destination)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
