#!/usr/bin/env python3
"""Downloads the save parser, GreyHak/sat_sav_parse, into ./sat_sav_parse.

Usage: python3 fetch_parser.py [directory]

Gets the commit named in PARSER_VERSION, the one this repo is tested with.
Does nothing if that commit is already there.
"""
import io
import pathlib
import shutil
import sys
import tarfile
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent


def fetch(dest):
    commit = (HERE / "PARSER_VERSION").read_text().strip()
    marker = dest / ".commit"
    if marker.exists() and marker.read_text() == commit:
        return
    if dest.exists() and not marker.exists():
        sys.exit(f"{dest} exists but wasn't made by this script; remove it or name another directory")
    url = f"https://codeload.github.com/GreyHak/sat_sav_parse/tar.gz/{commit}"
    with urllib.request.urlopen(url, timeout=60) as r:
        archive = io.BytesIO(r.read())
    new = dest.with_name(dest.name + ".new")
    shutil.rmtree(new, ignore_errors=True)
    with tarfile.open(fileobj=archive) as tar:
        tar.extractall(new, filter="data")
    unpacked = next(new.iterdir())  # sat_sav_parse-<commit>
    (unpacked / ".commit").write_text(commit)
    shutil.rmtree(dest, ignore_errors=True)
    unpacked.rename(dest)
    new.rmdir()
    print(f"parser {commit[:12]} in {dest}")


if __name__ == "__main__":
    fetch(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "sat_sav_parse").resolve())
