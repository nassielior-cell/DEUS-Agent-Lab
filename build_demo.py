# SPDX-License-Identifier: MPL-2.0
"""Validate the recorded Python decisions and copy the browser demo into Pages."""

import argparse
from pathlib import Path

import background

ROOT = Path(__file__).resolve().parent
FILES = {"index.html", "policy.js", "home.js", "home.css", "phase0.webp", "phase1.webp", "phase3.webp"}


def verify_directory(folder, allow_missing=False):
    if folder.is_symlink() or folder.is_junction():
        raise ValueError(f"Expected a regular directory: {folder.name}")
    found = set()
    for path in folder.iterdir():
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Unexpected file type: {path.name}")
        found.add(path.name)
    if found - FILES or (not allow_missing and FILES - found):
        raise ValueError(f"Unexpected file list in {folder.name}: {sorted(found ^ FILES)}")


def build(source, destination, check):
    verify_directory(source)
    if (source / "policy.js").read_text(encoding="utf-8") != background.script():
        raise ValueError("Stale policy.js. Review changes before running python -B background.py --write.")
    if not check:
        destination.mkdir(exist_ok=True)
    verify_directory(destination, allow_missing=not check)
    for name in sorted(FILES):
        path = destination / name
        expected = (source / name).read_bytes()
        if not check:
            path.write_bytes(expected)
        if path.read_bytes() != expected:
            raise ValueError(f"Stale browser file: {name}. Run python -B build_demo.py.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare without writing any files")
    build(ROOT / "product-demo", ROOT / "docs" / "demo", parser.parse_args().check)
    print("Demo and recorded decisions match.")

