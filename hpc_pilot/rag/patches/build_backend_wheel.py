"""Build the pinned library-only wheel without editing an installed distribution.

Usage: python build_backend_wheel.py UPSTREAM.whl OUTPUT_DIRECTORY
Only distribution metadata changes; all upstream Python files stay byte-identical.
"""

from __future__ import annotations

import argparse
import base64
import configparser
import csv
import hashlib
import io
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

UPSTREAM_URL = (
    "https://files.pythonhosted.org/packages/ab/ca/"
    "98b87b4f11402c5589b3b9a672ffc71b7c3cbe5c581c8235f56fcb73786c/"
    "rag_memory_plugin-1.0.0-py3-none-any.whl"
)
UPSTREAM_SHA256 = "6ebbbce054892eca8155c75f911b1b7538d319e7ca417f093e236e13d14eb37f"
VERSION = "1.0.0+hpcpilot.1"
OLD_INFO = "rag_memory_plugin-1.0.0.dist-info"
NEW_INFO = f"rag_memory_plugin-{VERSION}.dist-info"


def build(source: Path, output: Path) -> Path:
    """Apply the entry-point metadata patch to exactly the audited upstream wheel."""
    if hashlib.sha256(source.read_bytes()).hexdigest() != UPSTREAM_SHA256:
        raise ValueError("Upstream wheel SHA256 mismatch; refusing to patch")
    with ZipFile(source) as wheel:
        files = {name: wheel.read(name) for name in wheel.namelist()}
    ep_path = f"{OLD_INFO}/entry_points.txt"
    entries = configparser.ConfigParser()
    entries.read_string(files[ep_path].decode())
    if dict(entries["hermes_agent.plugins"]) != {"rag-memory": "rag_memory.plugin"}:
        raise ValueError("Unexpected upstream plugin entry points")
    entries.remove_section("hermes_agent.plugins")
    stream = io.StringIO()
    entries.write(stream)
    files[ep_path] = stream.getvalue().encode()
    metadata_path = f"{OLD_INFO}/METADATA"
    metadata = files[metadata_path].decode()
    if metadata.count("\nVersion: 1.0.0\n") != 1:
        raise ValueError("Unexpected upstream version metadata")
    files[metadata_path] = metadata.replace(
        "\nVersion: 1.0.0\n", f"\nVersion: {VERSION}\n"
    ).encode()
    del files[f"{OLD_INFO}/RECORD"]
    files = {name.replace(OLD_INFO + "/", NEW_INFO + "/"): data for name, data in files.items()}
    record = io.StringIO(newline="")
    writer = csv.writer(record, lineterminator="\n")
    for name, data in sorted(files.items()):
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        writer.writerow([name, f"sha256={digest}", len(data)])
    writer.writerow([f"{NEW_INFO}/RECORD", "", ""])
    files[f"{NEW_INFO}/RECORD"] = record.getvalue().encode()
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"rag_memory_plugin-{VERSION}-py3-none-any.whl"
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as wheel:
        for name, data in sorted(files.items()):
            info = ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            wheel.writestr(info, data)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    wheel = build(args.source, args.output)
    print(wheel)
    print("sha256=" + hashlib.sha256(wheel.read_bytes()).hexdigest())
