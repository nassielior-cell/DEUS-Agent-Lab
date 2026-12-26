# SPDX-License-Identifier: MPL-2.0
"""Offline publication checks. Run separately from backend discovery."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from build_demo import ROOT, build


class DemoPublication(unittest.TestCase):
    def test_published_files(self):
        build(ROOT / "product-demo", ROOT / "docs" / "demo", check=True)

    def test_corrupted_or_extra_file_is_detected(self):
        with TemporaryDirectory() as tmp:
            source, target = ROOT / "product-demo", Path(tmp)
            build(source, target, check=False)
            (target / "home.js").write_bytes(b"stale")
            with self.assertRaisesRegex(ValueError, "Stale browser file"):
                build(source, target, check=True)
            build(source, target, check=False)
            (target / "unexpected.txt").write_bytes(b"extra")
            with self.assertRaisesRegex(ValueError, "Unexpected file list"):
                build(source, target, check=True)


if __name__ == "__main__":
    unittest.main()
