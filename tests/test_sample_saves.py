"""Reads every save in tests/saves with the real parser (fetch_parser.py)."""
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SAVES = sorted((ROOT / "tests" / "saves").glob("*.sav"))
PARSER = ROOT / "sat_sav_parse"


@unittest.skipUnless(PARSER.exists(), "no parser; run fetch_parser.py")
class TestSampleSaves(unittest.TestCase):
    def test_parser_loads(self):
        code = "import sav_parse; from sav_data.resourcePurity import RESOURCE_PURITY; assert RESOURCE_PURITY; sav_parse.readFullSaveFile"
        subprocess.run([sys.executable, "-c", code], cwd=PARSER, check=True)

    @unittest.skipUnless(SAVES, "no saves in tests/saves")
    def test_saves(self):
        for save in SAVES:
            with self.subTest(save.name), tempfile.TemporaryDirectory() as tmp:
                os.mkdir(tmp + "/saves")
                copy = pathlib.Path(tmp, "saves", save.name)
                copy.write_bytes(save.read_bytes())
                os.utime(copy, (1e9, 1e9))
                subprocess.run([sys.executable, ROOT / "satisfactory_factory.py", "--saves", tmp + "/saves",
                                "--parser", PARSER, "--out", tmp + "/out.prom"], check=True)
                text = pathlib.Path(tmp, "out.prom").read_text()
                self.assertIn("satisfactory_factory_parse_ok 1", text)
                self.assertIn("satisfactory_factory_buildings{", text)


if __name__ == "__main__":
    unittest.main()
